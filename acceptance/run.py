"""Offline cancellation handoff exercise. Only use the adjacent service and synthetic cases."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
import argparse
import hashlib
import json
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory

SERVICE = Path(__file__).resolve().parent.parent / "service"
if (SERVICE / "roamloop_http" / "journal.py").is_file():
    sys.path.insert(0, str(SERVICE))
    from roamloop_http import __version__ as service_version
    from roamloop_http.contracts import Fault, encode, gid, need, parse_bindings, strict
    from roamloop_http.journal import Inbox
    from roamloop_http.provider import ORDER_QUERY, read_store, read_warehouse
    from roamloop_http.views import query
else:
    raise SystemExit("Keep acceptance/ beside the supplied service/ directory.")

SUITE = "roamloop.cancel-handoff.v1"
DECISIONS = ("evidence_clear", "review", "observe", "no_result")
METHODS = ("manual", "workflow")
EXAMPLES = SERVICE / "examples"


def digest(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()


def materials():
    """A fixed, independent allocation. Both parcels have three units, each SKU totals three."""
    mapping = strict((EXAMPLES / "bindings.json").read_bytes())
    allocations = mapping["orders"][0]["allocations"]
    allocations.append(dict(allocations[-1], shipment=11, qty=2))
    store = strict((EXAMPLES / "store.json").read_bytes())
    warehouse = strict((EXAMPLES / "warehouse.json").read_bytes())
    event = strict((EXAMPLES / "hook.json").read_bytes())
    fos = store["data"]["order"]["fulfillmentOrders"]["nodes"]
    fos[1]["lineItems"]["nodes"][0]["totalQuantity"] = 3
    warehouse["shipments"][0]["products"].append(
        {"id": 402, "inventory_items": [{"id": 412, "quantity": 2}]}
    )
    cases = {}

    def make(name, route="full_order"):
        card = deepcopy(
            {
                "route": route,
                "event": event,
                "reads": [{"shopify": store, "shipbob": warehouse}],
            }
        )
        cases[name] = card
        return card

    make("both_cancelled")
    earlier = make("warehouse_first")
    for parcel in earlier["reads"][0]["shipbob"]["shipments"]:
        parcel["last_update_at"] = "2026-07-02T15:09:00Z"

    mixed = make("one_completed", "shipment_api")
    wh = mixed["reads"][0]["shipbob"]
    wh["status"] = "Partially Fulfilled"
    wh["shipments"][1]["status"] = "Completed"

    changed = make("same_totals_different_boxes")
    for parcel in changed["reads"][0]["shipbob"]["shipments"]:
        for product in parcel["products"]:
            item = product["inventory_items"][0]
            item["quantity"] = 3 - item["quantity"]

    limited = make("missing_fulfillment")
    limited["reads"][0]["shopify"]["data"]["order"]["fulfillmentOrders"]["nodes"].pop()

    for name, route in (("one_request", "native_request"), ("open_order", "update")):
        card = make(name, route)
        card["event"]["cancelled_at"] = None
        order = card["reads"][0]["shopify"]["data"]["order"]
        order["cancelledAt"] = None
        start = 1 if route == "native_request" else 0
        for fo in order["fulfillmentOrders"]["nodes"][start:]:
            fo["status"] = "OPEN"
            fo["lineItems"]["nodes"][0]["remainingQuantity"] = 3
        if route == "update":
            wh = card["reads"][0]["shipbob"]
            wh["status"] = "Processing"
            for parcel in wh["shipments"]:
                parcel["status"] = "Processing"

    unstable = make("conflicting_reads", "shipment_api")
    unstable["reads"].insert(0, deepcopy(mixed["reads"][0]))
    unstable["reads"][1]["shipbob"]["shipments"][1]["last_update_at"] = (
        "2026-07-02T15:13:00Z"
    )
    return mapping, cases


class Replay:
    """Replace transport only. The service parses both API replies on every read."""

    def __init__(self, reads):
        self.reads = reads
        self.index = 0

    @property
    def current(self):
        return self.reads[min(self.index, len(self.reads) - 1)]

    def store(self, link, *, fence):
        def graph(document, variables):
            need(
                document == ORDER_QUERY
                and variables
                == {
                    "id": gid("Order", link.order),
                    "after": None,
                    "lineAfter": None,
                },
                "unexpected_query",
            )
            return self.current["shopify"]["data"]

        return read_store(graph, link.order, fence=fence)

    def warehouse(self, link, *, fence):
        reply = self.current["shipbob"]
        fence.shipments(reply)
        self.index += 1
        return read_warehouse(reply, link)


def run_case(mapping, card):
    shop, links = parse_bindings(encode(mapping).encode())
    event = card["event"]
    order = event["id"]
    replay = Replay(card["reads"])
    now = 1_783_005_600.0  # Fixed clock, 2026-07-02 15:20 UTC.
    with TemporaryDirectory(prefix="cancel-handoff-") as tmp:
        path = Path(tmp) / "fixture.sqlite"
        box = Inbox(path, shop, links, fixture=True, clock=lambda: now)
        need(
            box.enqueue(
                order,
                trigger=event["updated_at"],
                cancelled=event["cancelled_at"] is not None,
            )
            == "queued"
        )
        attempts = []
        for _ in range(box.max_attempts):
            job = box.once(lambda link: replay)
            row = box.show(order)
            result = row["result"]
            attempts.append({"phase": job["phase"], "reasons": result["reasons"]})
            if row["phase"] != "retry":
                break
            now = row["retry_at"]
        need(
            row["phase"] == "done" and replay.index == 2 * len(attempts),
            "incomplete_replay",
        )
        reader = Inbox(
            path, shop, links, fixture=True, readonly=True, clock=lambda: now
        )
        view = query(reader, "order_status", order_id=order, expected_generation=1)
        need(view["mode"] == "fixture" and view["generation"] == 1, "stale_result")
        action = "review"
        if view["cancel_clear"]:
            action = "evidence_clear"
        elif view["outcome"] == "observed_only":
            action = "observe"
        return {
            "decision": action,
            "outcome": view["outcome"],
            "attempts": attempts,
            "read_pairs": replay.index,
            "completed_seen": view["completed_seen"],
            "scope_changes": result["changes"],
            "unit_differences": [
                {"shipment": parcel["id"], **item}
                for parcel in result["shipments"]
                for item in parcel["items"]
                if item["expected"] != item["observed"]
            ],
        }


def rollup(mapping, card):
    """Independent comparison rule for this closed deck. Checks identities and marginal totals."""
    if any(reply != card["reads"][0] for reply in card["reads"][1:]):
        return "review"
    pair = card["reads"][0]
    store = pair["shopify"]["data"]["order"]
    warehouse = pair["shipbob"]
    fos = store["fulfillmentOrders"]["nodes"]
    parcels = warehouse["shipments"]
    expected_lines, expected_boxes, expected_products = Counter(), Counter(), Counter()
    for row in mapping["orders"][0]["allocations"]:
        expected_lines[
            (
                gid("FulfillmentOrder", row["fo"]),
                gid("FulfillmentOrderLineItem", row["fo_line"]),
                gid("LineItem", row["order_line"]),
            )
        ] += row["qty"]
        expected_boxes[row["shipment"]] += row["qty"]
        expected_products[row["product"], row["inventory"]] += row["qty"]
    lines, boxes, products = Counter(), Counter(), Counter()
    for fo in fos:
        for item in fo["lineItems"]["nodes"]:
            lines[fo["id"], item["id"], item["lineItem"]["id"]] += item["totalQuantity"]
    for parcel in parcels:
        for product in parcel["products"]:
            for item in product["inventory_items"]:
                boxes[parcel["id"]] += item["quantity"]
                products[product["id"], item["id"]] += item["quantity"]
    if (lines, boxes, products) != (expected_lines, expected_boxes, expected_products):
        return "review"
    if (
        not store["cancelledAt"]
        and not card["event"]["cancelled_at"]
        and all(fo["status"] == "OPEN" for fo in fos)
        and warehouse["status"] == "Processing"
        and all(p["status"] == "Processing" for p in parcels)
    ):
        return "observe"
    if (
        store["cancelledAt"]
        and card["event"]["cancelled_at"]
        and all(
            fo["status"] == "CANCELLED" and not fo["fulfillmentHolds"] for fo in fos
        )
        and not any(
            x["remainingQuantity"] for fo in fos for x in fo["lineItems"]["nodes"]
        )
        and warehouse["status"] == "Cancelled"
        and all(p["status"] == "Cancelled" for p in parcels)
    ):
        return "evidence_clear"
    return "review"


def guide(packet):
    """A human-readable projection of the raw synthetic records. No verdicts or case labels."""
    lines = [
        "# Cancellation handoff worksheet",
        "",
        "Record one judgment per card before opening the runner or test files.",
        "Use choices.json. Set method to manual or workflow. Replace every null.",
        "Use evidence_clear for matching cancellation evidence in this observation only,",
        "review for escalation or a required recheck, observe for routine observation,",
        "or no_result if your workflow cannot return a judgment.",
        "No decision authorizes a refund, message, shipment or release.",
        "",
        "Every card is independent. Use only these synthetic facts. All times are UTC.",
        "Each pair means one Shopify read followed by one ShipBob read.",
        "Read twice per attempt. Repeat the last pair when no later pair is supplied.",
        "The full_order route is a whole-order cancellation in the store.",
        "shipment_api allows separate parcel actions. native_request models a request",
        "on fulfillment 301 through the native connector. update is a routine store event.",
        "All events, IDs and readings here are fictional. Do not enter store data.",
        "",
        "## Independent allocation for all cards",
        "",
        "| Fulfillment | FO line | Order line | Box | Product | Inventory | Units |",
        "|---|---|---|---|---|---|---|",
    ]
    for a in packet["mapping"]["orders"][0]["allocations"]:
        lines.append(
            "| {fo} | {fo_line} | {order_line} | {shipment} | {product} | {inventory} | {qty} |".format(
                **a
            )
        )
    lines += [
        "",
        "## Cards",
        "",
        "All shown pages are terminal. There are no holds.",
        "See cards.json for complete payloads. Dates are 2026-07-02.",
        "",
    ]
    for cid, card in packet["cards"].items():
        event = card["event"]
        lines += [
            f"### {cid}",
            "",
            f"Route {card['route']}. Store updated {event['updated_at'][11:]}. "
            f"Cancellation time {(event['cancelled_at'] or 'absent')}.",
            "",
        ]
        for index, pair in enumerate(card["reads"], 1):
            order = pair["shopify"]["data"]["order"]
            wh = pair["shipbob"]
            lines.append(f"Pair {index}. Warehouse order {wh['status']}.")
            lines.append("")
            for fo in order["fulfillmentOrders"]["nodes"]:
                item = fo["lineItems"]["nodes"][0]
                lines.append(
                    f"- FO {fo['id'].split('/')[-1]} {fo['status']}, "
                    f"line {item['id'].split('/')[-1]}, {item['remainingQuantity']} "
                    f"remaining of {item['totalQuantity']}."
                )
            for parcel in wh["shipments"]:
                units = ", ".join(
                    f"{p['id']}/{i['id']} x {i['quantity']}"
                    for p in parcel["products"]
                    for i in p["inventory_items"]
                )
                lines.append(
                    f"- Box {parcel['id']} {parcel['status']}, "
                    f"updated {parcel['last_update_at'][11:]}, product/inventory {units}."
                )
            lines.append("")
    return "\n".join(lines)


def prepare(folder, mapping, cases):
    keys = list(cases)
    secrets.SystemRandom().shuffle(keys)
    cards = {f"C{i:02}": cases[k] for i, k in enumerate(keys, 1)}
    packet = {
        "schema": SUITE + ".cards",
        "nonce": secrets.token_hex(12),
        "mapping": mapping,
        "cards": cards,
    }
    choices = {
        "schema": SUITE + ".choices",
        "packet": digest(packet),
        "method": None,
        "decisions": dict.fromkeys(cards),
    }
    folder.mkdir(mode=0o700, exist_ok=False)
    for filename, value in (("cards.json", packet), ("choices.json", choices)):
        (folder / filename).write_text(
            json.dumps(value, indent=2) + "\n", encoding="utf-8"
        )
    (folder / "READ_FIRST.md").write_text(guide(packet), encoding="utf-8")
    return {
        "schema": SUITE + ".prepared",
        "packet": digest(packet),
        "count": len(cards),
        "next": "Read READ_FIRST.md, then edit only choices.json.",
    }


def read_file(folder, name, limit):
    path = folder / name
    need(
        not folder.is_symlink() and not path.is_symlink() and path.is_file(),
        "packet_file",
    )
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    need(len(raw) <= limit, "packet_size")
    return raw


def submitted(folder, mapping, cases):
    packet = strict(read_file(folder, "cards.json", 256_000))
    need(
        set(packet) == {"schema", "nonce", "mapping", "cards"}
        and packet["schema"] == SUITE + ".cards"
        and isinstance(packet["nonce"], str)
        and len(packet["nonce"]) == 24
        and all(c in "0123456789abcdef" for c in packet["nonce"])
        and encode(packet["mapping"]) == encode(mapping),
        "packet_version_or_scope",
    )
    labels = {digest(card): name for name, card in cases.items()}
    expected = [f"C{i:02}" for i in range(1, len(cases) + 1)]
    cards = packet["cards"]
    need(isinstance(cards, dict) and set(cards) == set(expected), "card_ids")
    order = {cid: labels.get(digest(cards[cid])) for cid in expected}
    need(set(order.values()) == set(cases), "changed_or_repeated_card")
    worksheet = read_file(folder, "READ_FIRST.md", 16_384)
    need(
        worksheet.replace(b"\r\n", b"\n") == guide(packet).encode(), "changed_worksheet"
    )
    choices = strict(read_file(folder, "choices.json", 8_192))
    need(
        set(choices) == {"schema", "packet", "method", "decisions"}
        and choices["schema"] == SUITE + ".choices"
        and choices["packet"] == digest(packet),
        "wrong_choices_file",
    )
    need(choices["method"] in METHODS, "choose_manual_or_workflow")
    answers = choices["decisions"]
    need(
        isinstance(answers, dict)
        and set(answers) == set(expected)
        and all(value in DECISIONS for value in answers.values()),
        "complete_all_decisions",
    )
    return order, choices


def report(mapping, cases, folder=None, rehearse=False):
    order = {f"C{i:02}": k for i, k in enumerate(cases, 1)}
    mode, choices = "local", None
    if folder is not None:
        order, choices = submitted(folder, mapping, cases)
        mode = "self_reported"
    elif rehearse:
        mode = "rehearsal"
        choices = {
            "method": "built_in_rollup",
            "decisions": {
                cid: rollup(mapping, cases[name]) for cid, name in order.items()
            },
        }
    results = []
    for cid, name in order.items():
        card = cases[name]
        row = {
            "id": cid,
            "case": name,
            "route": card["route"],
            **run_case(mapping, card),
        }
        if choices:
            other = choices["decisions"][cid]
            row["other_decision"] = other
            row["comparison"] = (
                "unavailable"
                if other == "no_result"
                else "same"
                if other == row["decision"]
                else "different"
            )
        results.append(row)
    data = {
        "schema": SUITE + ".report",
        "service": service_version,
        "mode": mode,
        "synthetic_only": True,
        "external_execution_verified": False,
        "scope": "Current synthetic evidence only. No physical stop, delivery or refund is verified.",
        "case_count": len(results),
        "decision_counts": dict(Counter(x["decision"] for x in results)),
    }
    if choices:
        data["comparison_method"] = choices["method"]
        counts = Counter(x["comparison"] for x in results)
        data["comparison_counts"] = {
            key: counts[key] for key in ("same", "different", "unavailable")
        }
        if folder is not None:
            data["packet"] = choices["packet"]
            data["choices_digest"] = digest(choices)
    return {**data, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--prepare",
        type=Path,
        metavar="NEW_DIR",
        help="Write an answer-free worksheet to a fresh directory.",
    )
    group.add_argument(
        "--compare",
        type=Path,
        metavar="DIR",
        help="Compare the completed synthetic worksheet to the local service.",
    )
    group.add_argument(
        "--record",
        type=Path,
        metavar="DIR",
        help="Validate and fingerprint choices without showing any decisions.",
    )
    group.add_argument(
        "--rehearse",
        action="store_true",
        help="Compare a built-in totals check with the local service.",
    )
    args = parser.parse_args()
    try:
        mapping, cases = materials()
        if args.prepare is not None:
            result = prepare(args.prepare, mapping, cases)
        elif args.record is not None:
            _, choices = submitted(args.record, mapping, cases)
            result = {
                "schema": SUITE + ".record",
                "packet": choices["packet"],
                "choices_digest": digest(choices),
                "method": choices["method"],
            }
        else:
            result = report(mapping, cases, args.compare, args.rehearse)
    except (OSError, Fault, sqlite3.Error, RecursionError) as error:
        code = error.code if isinstance(error, Fault) else type(error).__name__
        print(json.dumps({"schema": SUITE + ".error", "error": code}), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

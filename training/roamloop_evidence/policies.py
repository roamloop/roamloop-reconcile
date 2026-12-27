"""Deterministic policies. Every decision uses only the current public view."""

from .core import LINES


def decision(view, name="adaptive"):
    if name == "always_stop":
        return {"op": "stop"}
    verdicts = dict.fromkeys(LINES, "clear")
    if name == "always_clear":
        return {"op": "submit", "verdicts": verdicts}
    if name not in ("routed_clear", "routed", "adaptive", "fixed"):
        raise ValueError("unknown policy")
    for line in LINES:
        known = view["evidence"][line]
        manifest = view["manifest"][line]
        invoice = known.get("invoice")
        if not invoice:
            return {"op": "read", "source": "invoice", "line": line}
        hard = invoice["copies"] != 1 or invoice["units"] != manifest["units"]
        gap = False
        route = invoice["route"]
        needed = [route] + (["payment"] if invoice["terms"] == "prepaid" else [])
        if name == "fixed":
            needed = ["stock"] + (["payment"] if line != "C" else [])
        for source in needed:
            if hard and name == "adaptive":
                break
            if source not in known:
                return {"op": "read", "source": source, "line": line}
            doc = known[source]
            if doc is None:
                continue
            if source == "stock":
                hard |= doc["sku"] != manifest["sku"]
                gap |= doc["reserved"] < manifest["units"]
            elif source == "carrier":
                hard |= doc["shipped"] > 0
                gap |= not doc["booked"]
            else:
                hard |= doc["captured"] > manifest["due"]
                gap |= doc["captured"] < manifest["due"]
        if name != "routed_clear":
            verdicts[line] = "escalate" if hard else "review" if gap else "clear"
    return {"op": "submit", "verdicts": verdicts}

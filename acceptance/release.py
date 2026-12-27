"""Compare two passes over the same eight synthetic cases. No provider writes."""
from __future__ import annotations
from collections import Counter
from pathlib import Path
import argparse
import json
import sqlite3
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import desk
import run


def demo_rule(mapping, card, revised):
    """Two illustrative connector rules. Neither consults the expected decision."""
    reads = card['reads']
    if any(r != reads[0] for r in reads[1:]):
        return 'review'
    pair = reads[0]
    store = pair['shopify']['data']['order']
    wh = pair['shipbob']
    if not store['cancelledAt']:
        return run.rollup(mapping, card)
    expected = mapping['orders'][0]['allocations']
    if {run.gid('FulfillmentOrder',x['fo']) for x in expected} != {
        f['id'] for f in store['fulfillmentOrders']['nodes']
        if f['status'] == 'CANCELLED'
    }:
        return 'review'
    planned = Counter()
    received = Counter()
    for x in expected:
        planned[x['shipment'], x['product'], x['inventory']] += x['qty']
    for box in wh['shipments']:
        for product in box['products']:
            for sku in product['inventory_items']:
                received[box['id'], product['id'], sku['id']] += sku['quantity']
    if received != planned:
        return 'review'
    if not revised:
        return run.rollup(mapping, card)
    # Intentionally faulty. Adds a freshness check, but now trusts the first parcel alone.
    first = wh['shipments'][0]
    if first['last_update_at'] < card['event']['updated_at'] or first['status'] != 'Cancelled':
        return 'review'
    return 'evidence_clear'


def read_answers(source, model, cards, deck):
    run.need(not source.is_symlink(), 'source_path')
    if source.is_dir():
        order, data = run.submitted(source, model, cards)
        return data['method'], {order[k]: value for k, value in data['decisions'].items()}
    run.need(source.is_file(), 'source_path')
    response = run.strict(run.read_file(source.parent, source.name, 4096))
    desk.compare(deck, response)
    return 'walkthrough', {deck['evidence'][k]['name']:value for k,value in response['decisions'].items()}


def bundle(rows):
    cases = []
    snapshots = {'before': [], 'after': []}
    for row in rows:
        cases.append(dict(id=row['case'], checks=[dict(rule='exact', items=[row['reference']])]))
        for side in snapshots:
            if row[side] != 'no_result':
                snapshots[side].append(dict(id=row['case'], items=[row[side]]))
    return {'case.v1': {'version': 'case.v1', 'cases': cases}, **snapshots}


def evaluate(before=None, after=None, accepted=None):
    model, cards = run.materials()
    deck = desk.deck()
    if before is None and after is None:
        mode = 'synthetic_rule_demo'
        left, right = [{k:demo_rule(model, v, revised) for k,v in cards.items()} for revised in (False,True)]
    else:
        run.need(before is not None and after is not None, 'two_sources_required')
        mode, left = read_answers(before,model,cards,deck)
        other_mode, right = read_answers(after,model,cards,deck)
        run.need(mode == other_mode, 'different_methods')
    reference = {v['name']:v['result'] for v in deck['evidence'].values()}
    # The only eligible variance is a pre-existing, explicitly accepted warehouse-first order.
    # Bind it to the complete frozen deck, method and decisions. No flag can waive a new mismatch.
    exception_key = None
    if (left['warehouse_first'] == 'evidence_clear' and
        reference['warehouse_first'] == 'review' and
        deck['evidence']['R04']['reasons'] == ['warehouse_before_trigger']):
        exception_key = run.digest(dict(deck=deck['version'], method=mode, prior=left))
    run.need(accepted is None or accepted == exception_key, 'wrong_exception')
    rows = []
    for key in desk.ORDER:
        now, was, target = right[key], left[key], reference[key]
        if now == 'no_result':
            delta = 'missing'
        elif was == 'no_result':
            delta = 'new_observation'
        elif now == was:
            delta = 'unchanged'
        elif now == target:
            delta = 'aligned'
        elif was == target:
            delta = 'diverged'
        else:
            delta = 'changed_difference'
        carry = bool(accepted and key == 'warehouse_first' and now == was)
        rows.append(dict(case=key, before=was, after=now, reference=target, change=delta,
                         new_clear_conflict=now=='evidence_clear' and was!=now and target!='evidence_clear',
                         accepted_variance=carry, needs_check=now!=target and not carry))
    def summary(side):
        same = sum(r[side] == r['reference'] for r in rows)
        na = sum(r[side] == 'no_result' for r in rows)
        return dict(same=same, different=len(rows)-na-same, unavailable=na)
    result = dict(schema='roamloop.release-diff.v1', method=mode, synthetic_only=True,
                  external_execution_verified=False, worker=deck['worker'], deck=deck['version'],
                  before=summary('before'), after=summary('after'),
                  prior_warehouse_first_key=exception_key,
                  variances=[r['case'] for r in rows if r['accepted_variance']],
                  new_clear_conflicts=[r['case'] for r in rows if r['new_clear_conflict']],
                  changed=[r['case'] for r in rows if r['before']!=r['after']],
                  review=[r['case'] for r in rows if r['needs_check']], cases=rows)
    result['verdict'] = ('DIFFERENT' if result['after']['different']>len(result['variances']) else
                         'INCOMPLETE' if result['after']['unavailable'] else
                         'EXCEPTION' if result['variances'] else 'AGREES')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument('--demo',action='store_true',help='reproduce the equal-scores example, expected exit 1')
    p.add_argument('--before',type=Path,help='review directory or walkthrough JSON')
    p.add_argument('--after',type=Path,help='second review in the same format')
    p.add_argument('--accept-warehouse-first',metavar='KEY',help='retain an approved, unchanged timing exception from this baseline')
    p.add_argument('--export',type=Path,help='write case.v1 and both sets of labels into a new directory')
    a=p.parse_args()
    if (a.demo and (a.before or a.after)) or (not a.demo and not (a.before and a.after)):
        p.error('choose --demo or --before and --after')
    try:
        result=evaluate(a.before,a.after,a.accept_warehouse_first)
        if a.export:
            a.export.mkdir(mode=0o700,exist_ok=False)
            for name,content in bundle(result['cases']).items():
                (a.export/(name+'.json')).write_text(json.dumps(content,indent=2)+'\n',encoding='utf-8')
    except (run.Fault, OSError, sqlite3.Error, ValueError, TypeError, RecursionError, KeyError):
        print('Check both original packets, matching methods and versions, and a fresh output directory.',file=sys.stderr)
        return 2
    print(json.dumps(result,indent=2))
    return {'AGREES':0,'EXCEPTION':0,'DIFFERENT':1,'INCOMPLETE':3}[result['verdict']]


if __name__ == '__main__':
    raise SystemExit(main())

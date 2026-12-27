"""Build the local review and reproduce a saved decision against the actual worker."""
from __future__ import annotations
import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run

BATCH = "roamloop.release-trial.v1"
IMPACT = ("unsure", "add_test", "already_covered", "extra_work", "different_scope")
ORDER = ("same_totals_different_boxes", "both_cancelled", "one_completed", "warehouse_first",
         "one_request", "open_order", "missing_fulfillment", "conflicting_reads")

def deck():
    mapping, cards = run.materials()
    if set(cards) != set(ORDER):
        raise ValueError("unreviewed deck")
    report = run.report(mapping, cards, rehearse=True)
    decisions = {x['case']:x for x in report['results']}
    public = {f"R{n:02}":cards[name] for n,name in enumerate(ORDER, 1)}
    checks = {f"R{n:02}":dict(name=name, result=decisions[name]['decision'],
               rollup=decisions[name]['other_decision'],
               reasons=decisions[name]['attempts'][-1]['reasons'])
              for n,name in enumerate(ORDER, 1)}
    fixed = dict(schema=BATCH, worker=report['service'], mapping=mapping,
                 cases=public, evidence=checks)
    return dict(**fixed, version=run.digest(fixed))

def render(facts):
    import release
    tests = release.evaluate()
    if tests['deck'] != facts['version']:
        raise ValueError('changed worker')
    css = (HERE/'desk.css').read_text()
    script = "const trial = " + json.dumps(facts, ensure_ascii=True, separators=(',',':')) + '\nconst diffDemo = ' + json.dumps(tests,ensure_ascii=True,separators=(',',':')) + '\n' + (HERE/'desk.js').read_text()
    if '</script' in script.lower() or '</style' in css.lower():
        raise ValueError("unexpected delimiter")
    def code(s):
        return base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()
    logo=(HERE/'mark.svg').read_text().strip()
    return ((HERE/'desk.html.in').read_text().replace('@@CSS@@',css).replace('@@CSS_HASH@@',code(css))
            .replace('@@SCRIPT@@',script).replace('@@SCRIPT_HASH@@',code(script)).replace('@@LOGO@@',logo)
            .replace('@@ICON@@',base64.b64encode(logo.encode()).decode())).encode()

def compare(facts, response):
    keys={'schema','version','decisions','impact'}
    if not isinstance(response,dict) or set(response)!=keys or response['schema']!=BATCH or response['version']!=facts['version']:
        raise ValueError("wrong version")
    rows=[]
    for field,valid in [('decisions',run.DECISIONS),('impact',IMPACT)]:
        values=response[field]
        if not isinstance(values,dict) or values.keys()!=facts['cases'].keys() or any(v not in valid for v in values.values()):
            raise ValueError("incomplete labels")
    for cid,x in facts['evidence'].items():
        prior=response['decisions'][cid]
        verdict='unavailable' if prior=='no_result' else 'same' if prior==x['result'] else 'different'
        rows.append(dict(case=cid,comparison=verdict,workflow=prior,worker=x['result'],impact=response['impact'][cid]))
    return dict(schema=BATCH, synthetic=True, verified_external_use=False,
                comparison={k:sum(x['comparison']==k for x in rows) for k in ('same','different','unavailable')},
                suggested_regressions=[x['case'] for x in rows if x['impact']=='add_test'], rows=rows)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument('--build',action='store_true')
    group.add_argument('--check',action='store_true')
    group.add_argument('--compare',type=Path)
    args=p.parse_args()
    facts=deck()
    path=HERE/'index.html'
    if args.build:
        path.write_bytes(render(facts))
    elif args.check:
        if render(facts)!=path.read_bytes():
            raise SystemExit('Rebuild the desk from the current cases and worker')
        print('8 decisions and 8 rollups reproduced. The static file matches.')
    else:
        try:
            if (not args.compare.is_file() or args.compare.is_symlink()
                    or args.compare.stat().st_size>4096):
                raise ValueError('file')
            data=compare(facts,run.strict(args.compare.read_bytes()))
        except (run.Fault,ValueError,TypeError,OSError,RuntimeError,RecursionError):
            print('Use the unedited synthetic review JSON from this version.',file=sys.stderr)
            return 2
        print(json.dumps(data,indent=2))
    return 0
if __name__=='__main__':raise SystemExit(main())

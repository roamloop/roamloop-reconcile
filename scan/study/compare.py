"""Compare cancellation questions. Generates synthetic CSVs in an empty temporary directory.
Default path needs only Python 3.11+ and Node 22+. Optional comparison runs a
specific, independently installed open-source Python file. No user data is read.
"""
import argparse, contextlib, csv, hashlib, importlib.util, io, json, subprocess, tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

HERE=Path(__file__).resolve().parent
PIN='c16294e996d539574e517d088efa4ee41fdb5347840d9332a55f384bd49e6914'
SHOP=['Name','Id','Cancelled at','Financial Status','Total','Currency','Created at','Fulfillment Status']
WH=['Store Order ID','Shipment ID','Order Status','Ship Date']
NOW='2025-10-04 20:00:00 +0800'
DAY='2025-10-04'
EARLY=DAY+' 11:52:00'
LATE=DAY+' 12:07:00'
# Shop key, event-bearing parcel rows, expected report semantics.
FIXTURES=[
    ('single','#301',[('Shipped',LATE)],'later'),
    ('split','#302',[('Shipped',EARLY),('Shipped',LATE)],'later'),
    ('already sent','#303',[('Shipped',EARLY)],'before'),
    ('day only','#304',[('Shipped',DAY)],'uncertain'),
    ('withdrawn','#305',[('Cancelled',''),('Cancelled','')],'cancelled'),
    ('pending','#306',[('Processing','')],'uncertain'),
    ('mixed','#307',[('Cancelled',''),('Shipped',LATE)],'later'),
    ('unknown','#308',[],'unmatched'),
]

def table(path,columns,rows):
    with path.open('w',encoding='utf-8',newline='') as f:
        csv.writer(f).writerows([columns,*rows])

def build(shop,wh,subset):
    orders,shipments=[],[]
    def add(name,cancel,parcels):
        orders.append([name,str(58000+len(orders)),cancel,'paid','10.00','USD','2025-09-01 10:00:00 +0000','fulfilled' if not cancel else 'unfulfilled'])
        for state,when in parcels:
            if subset and state!='Shipped':continue
            row=[name,str(21000+len(shipments)),state,when]
            shipments.append(row)
            if name=='#302' and when==EARLY:shipments.append(row)
    for k in range(25):add('#'+str(k+500),'',[('Shipped',EARLY)])
    for _,key,parcels,_ in FIXTURES:add(key,NOW,parcels)
    table(shop,SHOP,orders)
    table(wh,WH,shipments)
    return shipments

def run_local(shop,wh):
    program="""import fs from 'node:fs'
import './engine.js'
const [shop,wh]=process.argv.slice(1).map(f=>fs.readFileSync(f,'utf8'))
const out=CancelScan.analyze(shop,wh,{oneStore:true,key:'name'})
console.log(JSON.stringify(Object.fromEntries(out.cases.map(x=>[x.ref,x.bucket]))))"""
    return json.loads(subprocess.check_output(['node','--input-type=module','-e',program,str(shop),str(wh)],cwd=HERE.parent,timeout=20))

def reference(source):
    if hashlib.sha256(source.read_bytes()).hexdigest()!=PIN:
        raise SystemExit('Expected the exact comparison file at 5266599839c4')
    spec=importlib.util.spec_from_file_location('order_reference',source)
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

def previous(m,shop,wh):
    args=SimpleNamespace(key_a='Name',key_b='Store Order ID',min_age_days=0)
    with contextlib.redirect_stdout(io.StringIO()):
        res=m.check_orders(m.read_table(str(shop)),m.read_table(str(wh)),args)
    assert res['total']==25 and res['match_rate']==1
    return {key:sorted(df['Name'].tolist()) for key,_,df,*_ in res['rows'] if key in ('E','G')}

def report(ref):
    with tempfile.TemporaryDirectory(prefix='cancellation-') as d:
        base=Path(d)
        a=base/'shop.csv'
        b=base/'shipments.csv'
        shipped=build(a,b,True)
        subset=run_local(a,b)
        cooccurrence=sorted({name for name,*_ in shipped if name.startswith('#3')})
        evidence=previous(ref,a,b) if ref else None
        if ref:assert evidence['E']==cooccurrence
        rows=build(a,b,False)
        original=run_local(a,b)
        assert original=={k:expected for _,k,_,expected in FIXTURES}
        # An ordinary grouped max works on clean timestamps with known UTC semantics.
        limit=datetime.fromisoformat(NOW).timestamp()
        cheap=sorted({k for k,_,state,when in rows if k.startswith('#3') and state=='Shipped'
            and len(when)==19 and datetime.fromisoformat(when+'+00:00').timestamp()>limit})
        flags=sorted(k for k,v in original.items() if v=='later')
        assert flags==cheap==['#301','#302','#307']
        table(b,WH,reversed(rows))
        assert original==run_local(a,b)
        return {'input':'synthetic','paid_controls':25,'cancellations':len(FIXTURES),
            'cancelled_with_shipped_row':cooccurrence, 'third_party_shipped_only':evidence,
            'exact_timestamp_baseline_later':cheap,'our_later':flags,
            'shipped_rows_only':subset,'all_statuses':original,'order_invariant_on_fixture':True}

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--reference',type=Path,help='Optional local copy of reconcile_audit.py. Review before execution.')
    args=ap.parse_args()
    data=report(reference(args.reference.resolve()) if args.reference else None)
    print(json.dumps(data,indent=2,sort_keys=True))

"""Tests use only the local synthetic service, including two shuffled submissions."""
import sys
import tempfile
import unittest
from pathlib import Path
import json
import subprocess

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import release
import desk
import run

def save(target,obj):
    target.write_text(json.dumps(obj),encoding='utf-8')

class Review(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.deck=desk.deck()
        cls.ref={k:v['result'] for k,v in cls.deck['evidence'].items()}

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def review(self,name,**edits):
        output=self.root/name
        save(output,{'schema':desk.BATCH, 'version':self.deck['version'],
                    'decisions':dict(self.ref,**edits),'impact':dict.fromkeys(self.ref,'unsure')})
        return output

    def packet(self,name,method='workflow',**edits):
        output=self.root/name
        mapping,cards=run.materials()
        run.prepare(output,mapping,cards)
        data=json.loads((output/'choices.json').read_text())
        packet=json.loads((output/'cards.json').read_text())
        names={run.digest(row):k for k,row in self.deck['cases'].items()}
        labels=dict(self.ref,**edits)
        data.update(method=method,decisions={k:labels[names[run.digest(card)]] for k,card in packet['cards'].items()})
        save(output/'choices.json',data)
        return output

    def cli(self,*args):
        return subprocess.run([sys.executable,'-IB',str(HERE/'release.py'),*args],capture_output=True,
                              text=True,timeout=20,cwd=self.root)

    def test_flat_totals_hide_one_regression(self):
        d=release.evaluate()
        self.assertEqual(d['before'],d['after'])
        self.assertEqual(d['before']['same'],7)
        self.assertEqual(d['changed'],['one_completed','warehouse_first'])
        self.assertEqual(d['review'],['one_completed'])
        self.assertEqual(d['new_clear_conflicts'],['one_completed'])
        self.assertFalse(d['external_execution_verified'])

    def test_worksheet_changes_by_name(self):
        a=self.packet('a',R04='evidence_clear')
        b=self.packet('b',R03='evidence_clear')
        d=release.evaluate(a,b)
        self.assertEqual(d['before'],d['after'])
        self.assertEqual(d['new_clear_conflicts'],['one_completed'])
        self.assertEqual(d['verdict'],'DIFFERENT')
        self.assertEqual(release.evaluate(a,self.packet('c'))['verdict'],'AGREES')

    def test_only_approved_unchanged_exception(self):
        a=self.packet('a',R04='evidence_clear')
        b=self.packet('b',R04='evidence_clear')
        d=release.evaluate(a,b)
        self.assertEqual(d['review'],['warehouse_first'])
        k=d['prior_warehouse_first_key']
        accepted=release.evaluate(a,b,k)
        self.assertEqual(accepted['review'],[])
        self.assertEqual(accepted['verdict'],'EXCEPTION')
        self.assertEqual(accepted['after']['different'],1)
        c=self.packet('c',R04='evidence_clear',R03='evidence_clear')
        self.assertEqual(release.evaluate(a,c,k)['review'],['one_completed'])
        with self.assertRaises(run.Fault):release.evaluate(c,a,k)
        with self.assertRaises(run.Fault):release.evaluate(a,c,'XXXX')

    def test_no_result_is_not_a_pass(self):
        a=self.review('a')
        b=self.review('b',R04='no_result')
        out=self.cli('--before',a,'--after',b,'--export',self.root/'pack')
        self.assertEqual(out.returncode,3,out.stderr)
        self.assertEqual(json.loads(out.stdout)['after']['unavailable'],1)
        self.assertEqual(len(json.loads((self.root/'pack/after.json').read_text())),7)
        self.assertEqual(self.cli('--before',b,'--after',a).returncode,0)

    def test_invalid_or_mixed_does_not_leak(self):
        a=self.packet('a')
        b=self.packet('b',method='manual')
        c=self.review('c')
        for other in [b,c]:
            self.assertEqual(self.cli('--before',a,'--after',other).returncode,2)
        save(c,{'extra':'sensitive sentinel'})
        out=self.cli('--before',self.review('d'),'--after',c)
        self.assertEqual(out.returncode,2)
        self.assertNotIn('sentinel',out.stderr+out.stdout)
        (a/'cards.json').write_text('[]')
        self.assertEqual(self.cli('--before',a,'--after',b).returncode,2)
        self.assertEqual(self.cli('--demo','--export',self.root).returncode,2)

    def test_exports(self):
        d=self.cli('--demo','--export','labels')
        self.assertEqual(d.returncode,1,d.stderr)
        files=release.bundle(release.evaluate()['cases'])
        for n,obj in files.items():
            self.assertEqual(json.loads((self.root/'labels'/(n+'.json')).read_text()),obj)
        self.assertEqual(len(files['case.v1']['cases']),8)

if __name__=='__main__':unittest.main()

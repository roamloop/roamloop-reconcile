"""Check the static walkthrough against an independent replay and malformed labels."""
from pathlib import Path
import copy
import json
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import desk

class DeskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = desk.deck()
        cls.response = dict(schema=desk.BATCH, version=cls.data['version'],
                            decisions={k:v['result'] for k,v in cls.data['evidence'].items()},
                            impact={k:'unsure' for k in cls.data['cases']})
    def test_decisions(self):
        self.assertEqual([r['result'] for r in self.data['evidence'].values()],
                         ['review','evidence_clear','review','review','review','observe','review','review'])
        self.assertEqual([k for k,r in self.data['evidence'].items() if r['rollup']!=r['result']],['R01','R04'])
        self.assertEqual(self.data['evidence']['R01']['reasons'],['inventory_changed'])
        self.assertEqual(self.data['evidence']['R04']['reasons'],['warehouse_before_trigger'])
        self.assertIn('completion_seen',self.data['evidence']['R08']['reasons'])
    def test_changes(self):
        a=copy.deepcopy(self.response)
        a['decisions'].update(R01='no_result', R04='evidence_clear')
        a['impact'].update(R04='add_test', R06='extra_work')
        out=desk.compare(self.data,a)
        self.assertEqual(out['comparison'],dict(same=6,unavailable=1,different=1))
        self.assertEqual(out['suggested_regressions'],['R04'])
        self.assertFalse(out['verified_external_use'])
    def test_no_free_form_data(self):
        for key,value in [('version','?'),('note','name'),('impact',{}),('decisions',None),('schema','legacy')]:
            a=copy.deepcopy(self.response)
            a[key]=value
            with self.assertRaises(ValueError):desk.compare(self.data,a)
        for key in ['decisions','impact']:
            a=copy.deepcopy(self.response)
            a[key]['R03']='invalid sample'
            with self.assertRaises(ValueError):desk.compare(self.data,a)
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'sample.json'
            def check():
                return subprocess.run([sys.executable,'-IB',str(HERE/'desk.py'),'--compare',str(path)],cwd=tmp,
                                      capture_output=True,text=True,timeout=30)
            path.write_text(json.dumps(self.response))
            out=check()
            self.assertEqual(out.returncode,0)
            self.assertEqual(json.loads(out.stdout)['comparison']['same'],8)
            for value in [b'{"note":"do-not-print"}',b'\xff',b'{"x":42,"x":43}',b'a'*4097]:
                path.write_bytes(value)
                out=check()
                self.assertEqual(out.returncode,2)
                self.assertNotIn('do-not-print',out.stdout+out.stderr)
                self.assertNotIn('Traceback',out.stderr)
    def test_manifest(self):
        content=desk.render(self.data)
        self.assertNotIn(b'@@',content)
        self.assertIn(b"connect-src 'none'",content)
        self.assertEqual(content,(HERE/'index.html').read_bytes())
if __name__=='__main__':unittest.main()

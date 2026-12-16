"""P5 offline negotiation and real-Master cultivation regression. No live authentication."""
import copy
import json
import shutil
import subprocess
import sys
import unittest
import uuid
from unittest.mock import patch
from pathlib import Path
from adapters.otonote import InputError
from local_app.data import ROOT
from local_app.resource import ComputeLease
from local_app.server import Application
from p5.negotiation import Negotiation,UpgradeRequired

class OfflineIpcTests(unittest.TestCase):
    def test_errors_are_codepage_independent_and_do_not_echo_rejected_fields(self):
        for value in ({'scenario':'failure'},{'scenario':'normal','password':'REJECTED_TEST_MARKER'}):
            process=subprocess.run([sys.executable,'-c','from p5.sync_worker import run;raise SystemExit(run())'],
                input=json.dumps(value).encode('utf-8'),stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=ROOT,timeout=5)
            self.assertEqual(process.returncode,2)
            self.assertTrue(process.stdout.isascii())
            message=json.loads(process.stdout)
            self.assertEqual(message['type'],'error')
            self.assertNotIn(b'REJECTED_TEST_MARKER',process.stdout+process.stderr)
    def test_pinned_decoders_load_without_sdk_configuration_and_reject_changed_source(self):
        from p5.sync_worker import pinned_component
        source=ROOT/'build/test/research/growth-exporter/windows-alpha3/ournotes-growth-windows-x64'
        directory=ROOT/'build/test/p5/tests'/uuid.uuid4().hex
        (directory/'tools').mkdir(parents=True)
        try:
            pin=json.loads((ROOT/'p5/component-pin.json').read_bytes())
            for name in pin['files']:shutil.copy2(source/name,directory/name)
            _,version,_=pinned_component(str(directory));self.assertEqual(version,'1.0.2')
            self.assertFalse(list(directory.rglob('*.xml')))
            changed=directory/'tools/growth_export.py';changed.write_bytes(changed.read_bytes()+b'\n# changed')
            with self.assertRaises(ValueError):pinned_component(str(directory))
        finally:shutil.rmtree(directory)

class NegotiationTests(unittest.TestCase):
    def test_bounded_upgrade_and_no_authentication_afterwards(self):
        n=Negotiation('1.0.2',lambda method,version: True if version=='1.0.6' else (_ for _ in ()).throw(UpgradeRequired('1.0.6')))
        self.assertTrue(n.public('GetServerList'));self.assertEqual(n.version,'1.0.6');self.assertEqual(len(n.calls),2)
        n.authentication_started=True
        with self.assertRaises(ValueError):n.public('Version')
    def test_loop_malformed_recommendation_and_private_method_rejected(self):
        for value in ('1.0.2','invalid','2.0'):
            n=Negotiation('1.0.2',lambda *_:(_ for _ in ()).throw(UpgradeRequired(value)))
            with self.assertRaises(ValueError):n.public('GetServerList')
            self.assertLessEqual(len(n.calls),2)
        n=Negotiation('1.0.2',lambda *_:True)
        with self.assertRaises(ValueError):n.public('PlayerLogin')

class InstrumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.dir=ROOT/'build/test/p5/tests'/uuid.uuid4().hex;self.app=Application(self.dir)
    def tearDown(self):self.app.close();shutil.rmtree(self.dir)
    def edit(self,identity,owned,level):
        return self.app.revise({'format':'ournotes-team-up.cultivation-overrides/1','baseRevision':self.app.report['snapshot']['revision'],
            'changes':[{'kind':'bandItems','id':identity,'fields':{'owned':owned,'level':level}}]})
    def operation(self,op):return self.app.revise({'operation':op,'baseRevision':self.app.report['snapshot']['revision']})
    def test_item_edit_undo_redo_restore_cache_and_restart(self):
        original=copy.deepcopy(self.app.report);row=next(i for i in self.app.library()['instruments'] if i['growth']['owned'] is True)
        level=next(n for n in row['levels'] if n!=row['growth']['level'])
        cache=self.dir/'cache/fake.json';cache.write_text('{}')
        self.edit(row['id'],True,level);self.assertFalse(cache.exists());self.assertEqual(original['facts'],self.app.report['facts'])
        self.assertTrue(self.app.journal.info()['modified']);self.assertTrue(self.app.validation['ready'])
        self.app.close();self.app=Application(self.dir)
        self.assertEqual(next(i for i in self.app.library()['instruments'] if i['id']==row['id'])['growth']['level'],level)
        self.operation('undo');self.assertEqual(self.app.report['snapshot']['player']['bandItemFacts'],original['snapshot']['player']['bandItemFacts'])
        self.operation('redo');self.operation('restore');self.assertFalse(self.app.journal.info()['modified'])
    def test_unknown_blocks_compute_and_invalid_levels_or_fake_ownership_do_not_write(self):
        item=self.app.library()['instruments'][0];before=self.app.journal.path.read_bytes()
        for identity,owned,level in [(item['id'],True,9999),(999999,True,1),(item['id'],False,3),(item['id'],1,3),(item['id'],True,True)]:
            with self.assertRaises((InputError,ValueError)):self.edit(identity,owned,level)
            self.assertEqual(self.app.journal.path.read_bytes(),before)
        self.edit(item['id'],None,None);self.assertFalse(self.app.validation['ready'])
        self.operation('undo');self.assertTrue(self.app.validation['ready'])
    def test_write_failure_keeps_both_files_and_legacy_journal_is_readable(self):
        row=next(i for i in self.app.library()['instruments'] if i['growth']['owned'] is True)
        before={p:p.read_bytes() for p in [self.app.journal.path,self.app.report_path]}
        from local_app import cultivation
        original=cultivation.atomic
        def fault(path,value):
            if path==self.app.report_path:raise OSError('offline fault')
            return original(path,value)
        with patch.object(cultivation,'atomic',side_effect=fault),self.assertRaises(OSError):self.edit(row['id'],False,None)
        for p,raw in before.items():self.assertEqual(p.read_bytes(),raw)
        self.app.close()
        legacy=json.loads(self.app.journal.path.read_bytes());legacy['format']='ournotes-team-up.cultivation-journal/1';legacy.pop('originalItems');legacy['undo']=[legacy['originalEligible']]
        self.app.journal.path.write_text(json.dumps(legacy),encoding='utf-8');self.app=Application(self.dir)
        self.assertTrue(self.app.journal.info()['canUndo']);self.operation('undo')

if __name__=='__main__':unittest.main()

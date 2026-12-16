"""Raw JSON transaction tests use synthetic observations and real reviewed tables, never accounts."""
import copy
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
import uuid
from adapters.otonote import InputError
from local_app.data import ROOT
from local_app.server import Application
from local_app.resource import ComputeLease

class RawImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.root=ROOT/'build/test/p5/raw-tests'/uuid.uuid4().hex;self.root.mkdir(parents=True)
        shutil.copytree(ROOT/'build/test/synthetic-datasets',self.root/'datasets')
        self.app=Application(self.root);self.app.experimental=True
        self.original=copy.deepcopy(self.app.report)
        self.raw=json.loads((ROOT/'build/test/research/growth-exporter/synthetic-exclusive-output.json').read_bytes())
        self.raw['growth']['memberCards'][0].update(cardRank=2,awakeCount=1)
        self.threshold=patch('local_app.raw_growth.thresholds',side_effect=ValueError('offline'));self.threshold.start()
    def tearDown(self):
        self.threshold.stop();self.app.close();self.app.media.thread.join(2);shutil.rmtree(self.root)
    def preview(self):return self.app.update_files('preview',{'text':json.dumps(self.raw),'name':'raw-test.json'})
    def review(self,p):
        r=next(r for r in p['rawReview']['records'] if r['kind']=='members')
        return self.app.update_files('review-raw',{'id':p['id'],'sameAccount':True,'reviews':[
            {'key':r['key'],'confirmed':True,'values':{f['key']:f['suggested'] for f in r['fields']}}]})
    def commit(self,p,**extra):return self.app.update_files('confirm',{'id':p['id'],'sameAccount':True,'manualReconciled':True,**extra})
    def test_preview_guard_manual_commit_undo_restart_and_retention(self):
        before=[p.read_bytes() for p in (self.app.report_path,self.app.journal.path)]
        p=self.preview();self.assertFalse(p['canCommit']);self.assertTrue(p['rawReview']['records'])
        with self.assertRaises(InputError):self.commit(p)
        self.assertEqual(before,[p.read_bytes() for p in (self.app.report_path,self.app.journal.path)])
        p=self.review(p);cache=self.root/'cache/stale.json';cache.write_text('{}')
        self.commit(p);self.assertFalse(cache.exists());self.assertEqual(self.app.report['counts'],self.original['counts'])
        self.assertFalse(self.app.report['rawImport']['sourceVerified']);self.assertIsNone(self.app.report['source']['sourceReleaseId'])
        self.app.close();self.app.media.thread.join(2);self.app=Application(self.root);self.app.experimental=True
        self.assertEqual(self.app.report['rawImport']['mode'],'explicit-game-ui-review')
        self.app.update_files('undo',{'baseRevision':self.app.report['snapshot']['revision']})
        self.assertEqual(self.app.report['snapshot']['eligible'],self.original['snapshot']['eligible'])
    def test_wrong_region_unknown_card_bad_stage_and_unreviewed_commit_rejected(self):
        for mutation in ('region','id','stage','extra'):
            old=copy.deepcopy(self.raw)
            if mutation=='region':self.raw['source']['region']='JP'
            elif mutation=='id':self.raw['growth']['memberCards'][0]['masterId']=99999999
            elif mutation=='stage':self.raw['growth']['memberCards'][0]['cardRank']=0
            else:self.raw['derived']={'password':'QA_REJECTED_VALUE'}
            with self.assertRaises(InputError):self.preview()
            self.raw=old
        p=self.review(self.preview())
        with self.assertRaises(InputError):self.app.update_files('confirm',{'id':p['id'],'sameAccount':True})
        self.app.experimental=False
        with self.assertRaises(InputError):self.commit(p)

    def test_native_growth_saves_known_cards_and_retains_unknown_after_restart(self):
        self.raw['source'].update(kind='direct_game_read',clientVersion='1.8.1',masterVersion='f'*32)
        self.raw['growth']['memberCards'].append({**self.raw['growth']['memberCards'][0],'masterId':999999})
        ticket=self.app.account_sync.handle('begin',{})
        result=self.app.account_sync.handle('apply',{**ticket,'snapshot':self.raw})
        self.assertTrue(result['updated'])
        self.assertEqual([row['id'] for row in result['skipped'] if row['kind']=='members'],[999999])
        self.assertEqual(self.app.report['observations']['memberCards'][-1]['masterId'],999999)
        self.app.close();self.app.media.thread.join(2)
        self.app=Application(self.root);self.app.experimental=True
        self.assertEqual(self.app.account_sync.state()['status'],'needs-data')
        resumed=self.app.account_sync.handle('resume',{})
        self.assertEqual(resumed['skipped'],result['skipped'])
        self.assertEqual(self.app.account()['pendingGrowth'],len(result['skipped']))
    def test_write_failure_and_manual_conflict_keep_existing_library(self):
        identity=self.raw['growth']['memberCards'][0]['masterId']
        card=next(r for r in self.app.report['snapshot']['eligible']['members'] if r['id']==identity)
        self.app.revise({'format':'ournotes-team-up.cultivation-overrides/1','baseRevision':self.app.report['snapshot']['revision'],
            'changes':[{'kind':'members','id':identity,'fields':{'level':card['level']-1}}]})
        p=self.review(self.preview());self.assertGreater(p['conflicts'],0)
        before={p:p.read_bytes() for p in (self.app.report_path,self.app.journal.path)}
        from local_app import cultivation
        original=cultivation.atomic
        def fail(path,value):
            if path==self.app.report_path:raise OSError('QA write fault')
            return original(path,value)
        with patch.object(cultivation,'atomic',side_effect=fail),self.assertRaises(InputError):self.commit(p)
        for path,raw in before.items():self.assertEqual(path.read_bytes(),raw)
        self.commit(p)
        self.assertEqual(next(r['level'] for r in self.app.report['snapshot']['eligible']['members'] if r['id']==identity),1)

if __name__=='__main__':unittest.main()

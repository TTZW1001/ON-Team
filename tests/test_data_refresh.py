"""Real public revision; synthetic growth below is exclusively a compatibility test."""
import copy
import json
import shutil
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from local_app.data import Catalog,ROOT,DATA
from local_app.server import Application
from local_app.updates import Updater,BUILD,CLIENT,IDENTITY
from local_app.compatibility import validate_dataset
from local_app.resource import ComputeLease

FIXTURE=ROOT/'build/test/p5-data-refresh'
EXE=ROOT/'target/release/ON-Team.exe'


@unittest.skipUnless((FIXTURE/'deck-data.json').exists() and EXE.exists(),'private public-data fixture/build not available')
class DataRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lease=ComputeLease();cls.lease.__enter__()
        cls.data=json.loads((FIXTURE/'deck-data.json').read_bytes())
        cls.base=json.loads(DATA.read_bytes())
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.path=FIXTURE/'tests'/uuid.uuid4().hex
        self.app=Application(self.path,binary=EXE,worker_args=['--compute']);self.app.experimental=True
        self.before=copy.deepcopy(self.app.report)
    def tearDown(self):
        self.app.close();self.app.media.thread.join(2)
        self.path.resolve().relative_to((FIXTURE/'tests').resolve());shutil.rmtree(self.path)
    def transport(self,address,maximum):
        if address.startswith(BUILD+'?clock='):address=BUILD
        if address==BUILD:name='music-build.json'
        elif address==IDENTITY:name='identity.json'
        elif address==CLIENT:name='game-client-manifest.json'
        elif '/team-builder/' in address:name='metadata.json'
        elif address.endswith('manifest.json'):name='replay-manifest.json'
        elif address.endswith('deck-data.json'):name='deck-data.json'
        else:raise AssertionError(address)
        raw=(FIXTURE/name).read_bytes();self.assertLessEqual(len(raw),maximum)
        receipt=FIXTURE/(name+'.receipt.json')
        if not receipt.exists():receipt=FIXTURE/(Path(name).stem+'.receipt.json')
        headers=json.loads(receipt.read_bytes())['headers'] if receipt.exists() else {}
        return raw,headers,.1
    def refresh(self):
        u=Updater(self.app,self.app.store,self.transport);u.run()
        self.assertEqual(u.state()['phase'],'updated',u.state())
        return u
    def test_latest_public_revision_passes_both_guards_and_preserves_growth(self):
        self.refresh();c=self.app.catalog
        self.assertEqual(c.sources['resourceVersion'],'1.0.6.800.ed4cb6f0')
        self.assertEqual(len(c.songs),91)
        self.assertIn('71',c.cards['members']);self.assertIn('74',c.cards['snaps'])
        self.assertEqual(self.app.report['snapshot']['eligible'],self.before['snapshot']['eligible'])
        self.assertEqual(self.app.report['facts'],self.before['facts'])
        self.assertFalse(c.compatibility['ruleTablesUnchanged']);self.assertEqual(len(c.compatibility['reviewedRuleTables']),5)
        self.assertTrue(self.app.validation['ready'])
        self.app.close();self.app=Application(self.path,binary=EXE,worker_args=['--compute'])
        self.assertEqual(self.app.catalog.data_sha,c.data_sha)
        self.assertEqual(self.app.report['snapshot']['eligible'],self.before['snapshot']['eligible'])
    def test_strict_import_rejects_unknown_effect_and_native_isolates_only_affected_arena_card(self):
        data=copy.deepcopy(self.data);t=data['master']['MasterGekisouSkillEffect']
        t['rows'][-1][t['columns'].index('_effectValue')]+=1
        with self.assertRaises(ValueError):validate_dataset(data,self.base)
        invalid=self.path/'invalid.json';invalid.write_text(json.dumps(data),encoding='utf-8')
        from types import SimpleNamespace
        c=SimpleNamespace(path=invalid,data_sha='invalid')
        messages=[]
        report=copy.deepcopy(self.app.report)
        members=report['snapshot']['eligible']['members']
        members.append({**members[0],'id':71})
        self.app.execute(report,{'operation':'validate'},messages.append,catalog=c)
        pools=next(v['cardPools'] for v in messages if v['type']=='validation')
        self.assertEqual(pools['live']['members'],dict(eligible=len(members),excluded=[]))
        self.assertEqual(pools['arena']['members']['eligible'],len(members)-1)
        self.assertEqual([v['id'] for v in pools['arena']['members']['excluded']],[71])
        self.assertEqual(pools['arena']['snaps'],pools['live']['snaps'])
    def test_missing_cards_resume_from_memory_without_relogin_or_writing_account(self):
        raw=json.loads((ROOT/'build/test/research/growth-exporter/synthetic-exclusive-output.json').read_bytes())
        raw['growth']['memberCards'][0].update(masterId=71,exp=0,cardRank=1,awakeCount=1,liveSkillLevel=1,gekisouSkillLevel=1)
        raw['growth']['supportCards'][0].update(masterId=74,exp=0,cardRank=1)
        before={p:p.read_bytes() for p in (self.app.report_path,self.app.journal.path)}
        with patch('local_app.raw_growth.thresholds',side_effect=ValueError('offline')):
            job=self.app.account_sync.handle('begin',{})
            pending=self.app.account_sync.handle('preview',{**job,'snapshot':raw})
            self.assertTrue(pending['needsDataUpdate']);self.assertEqual(pending['missingCards'],{'members':1,'snaps':1})
            self.refresh()
            preview=self.app.account_sync.handle('resume',{})
        self.assertFalse(preview['canCommit']);self.assertTrue(preview['rawReview']['records'])
        self.assertTrue(any(r['kind']=='members' and r['id']==71 for r in preview['rawReview']['records']))
        self.assertEqual(self.app.report['snapshot']['eligible'],self.before['snapshot']['eligible'])
        self.assertEqual(self.app.journal.path.read_bytes(),before[self.app.journal.path])
        self.assertNotIn('_snapshot',self.app.account_sync.job)
    def test_new_card_rules_validate_with_native_core_synthetic_growth_only(self):
        self.refresh();report=copy.deepcopy(self.app.report);c=self.app.catalog;s=report['snapshot']
        for kind,identity in [('members',71),('snaps',74)]:
            rules=c.edit_rules(kind,identity);row={'id':identity,'level':min(rules['levels']),'rank':min(rules['ranks'])}
            if kind=='members':row.update(awake=min(rules['awake']),liveSkillLevel=min(rules['liveSkillLevel']),gekisouSkillLevel=min(rules['gekisouSkillLevel']))
            s['eligible'][kind].append(row)
            s['ownedFacts']['memberIds' if kind=='members' else 'snapIds'].append(identity)
        messages=[];self.app.execute(report,{'operation':'validate'},messages.append,catalog=c)
        self.assertTrue(next(v for v in messages if v['type']=='validation')['ready'])
    def test_same_owned_team_free_and_challenge_old_new_data_core_comparison(self):
        team=dict(members=list(range(21,26)),snaps=list(range(21,26)))
        observed=[]
        for revision in ('old','updated'):
            if revision=='updated':self.refresh()
            c=self.app.catalog;e=next(e for e in c.events if e['id']==3);pair=e['challengeSongs'][0]
            song=next(s for s in c.songs if s['id']==pair['musicId'])
            for mode in ('free','challenge'):
                p=dict(operation='fixed',goal='pt',mode=mode,eventId=e['id'],musicId=song['id'],scoreId=song['difficulties'][0]['scoreId'],budgetMs=3000,members=team['members'],snaps=team['snaps'])
                if mode=='free':p['boost']=0
                else:p.update(challengeMusicId=pair['challengeMusicId'],challengeConsumption=min(c.challenge_counts))
                messages=[];metrics=self.app.execute(self.app.report,p,messages.append,wall=20)
                self.assertEqual(metrics['reason'],'exited')
                value=next(v for v in messages if v['type']=='result');self.assertTrue(value['teams'])
                observed.append({'revision':revision,'mode':mode,'team':value['teams'][0]})
        for mode in ('free','challenge'):
            old,new=[r['team'] for r in observed if r['mode']==mode]
            self.assertEqual(old['power'],new['power']);self.assertEqual(old['meanScore'],new['meanScore'])
        (FIXTURE/'fixed-comparison.json').write_text(json.dumps({'gameVerified':False,'formulaRewritten':False,'observations':observed},indent=2),encoding='utf-8')


if __name__=='__main__':unittest.main()

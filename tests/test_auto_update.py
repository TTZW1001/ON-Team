"""Automatic updates: synthetic observations + real reviewed tables, no authentication."""
import copy,json,shutil,sys,threading,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from local_app.data import ROOT
from local_app.server import Application
from local_app.resource import ComputeLease
from local_app.updates import Updater
from local_app.library_updates import fingerprint
sys.path.insert(0,str(ROOT/'tests'))
from test_arena import transport

OUT=ROOT/'build/test/p5-auto-update'
EXE=ROOT/'target/release/ON-Team.exe'

class AutomaticUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.home=OUT/'tests'/uuid.uuid4().hex
        self.app=Application(self.home,binary=EXE,worker_args=['--compute']);self.app.experimental=True
        updater=Updater(self.app,self.app.store,transport);updater.run();self.assertEqual(updater.state()['phase'],'updated')
        self.before=copy.deepcopy(self.app.report)
        self.raw=json.loads((ROOT/'build/test/research/growth-exporter/synthetic-exclusive-output.json').read_bytes())
        self.raw['source'].update(kind='direct_game_read',clientVersion='1.1.0')
        self.raw['growth']['memberCards'][0].update(cardRank=2,awakeCount=1)
        self.threshold=patch('local_app.raw_growth.thresholds',side_effect=ValueError('OFFLINE_QA'));self.threshold.start()
    def tearDown(self):
        self.threshold.stop();self.app.close();self.app.media.thread.join(2)
        self.home.resolve().relative_to((OUT/'tests').resolve());shutil.rmtree(self.home)
    def update(self):return self.app.update_files('apply',{'name':'ournotes-growth.json','text':json.dumps(self.raw)})
    def unchanged(self,before):
        self.assertEqual({p:p.read_bytes() for p in before},before)
    def saved(self):return {p:p.read_bytes() for p in (self.app.report_path,self.app.journal.path)}
    def seed_new_raw_cards(self):
        # First acquisition must exercise real exp-bearing rows, unlike legacy
        # OtoNote imports which stored only explicit levels.
        from local_app.cultivation import create
        for group,kind,key in [('memberCards','members','memberIds'),('supportCards','snaps','snapIds')]:
            identity=self.raw['growth'][group][0]['masterId']
            for name in ('facts','snapshot'):
                s=self.app.report[name];s['eligible'][kind]=[r for r in s['eligible'][kind] if r['id']!=identity]
                s['ownedFacts'][key]=[i for i in s['ownedFacts'][key] if i!=identity]
            self.app.report['counts'][kind]=len(self.app.report['snapshot']['eligible'][kind])
        self.app.journal.commit(create(self.app.report),self.app.report_path)
    def test_raw_file_single_action_saves_without_any_acknowledgement_and_undo_restores(self):
        result=self.update();self.assertTrue(result['updated']);self.assertIsNone(self.app.library_updates.pending)
        self.assertNotEqual(self.app.report['snapshot']['revision'],self.before['snapshot']['revision'])
        self.assertEqual(self.app.report['rawImport']['mode'],'automatic-local-projection')
        self.assertFalse(self.app.report['rawImport']['sourceVerified']);self.assertFalse(self.app.report['datasetBinding']['matchesLiveSource'])
        self.assertEqual(self.app.report['snapshot']['player']['vipRank'],self.before['snapshot']['player']['vipRank'])
        self.assertGreaterEqual(self.app.report['counts']['members'],self.before['counts']['members'])
        revision=self.app.report['snapshot']['revision'];backups=list((self.home/'library-update-history').glob('*.json'))
        self.assertTrue(self.update()['updated']);self.assertEqual(self.app.report['snapshot']['revision'],revision)
        self.assertEqual(list((self.home/'library-update-history').glob('*.json')),backups)
        self.app.update_files('undo',{'baseRevision':self.app.report['snapshot']['revision']})
        self.assertEqual(self.app.report['snapshot']['eligible'],self.before['snapshot']['eligible'])
    def test_native_ticket_auto_saves_but_never_accepts_credentials_over_http(self):
        job=self.app.account_sync.handle('begin',{})
        with self.assertRaises(ValueError):self.app.account_sync.handle('apply',{**job,'snapshot':self.raw,'password':'OFFLINE_ONLY'})
        result=self.app.account_sync.handle('apply',{**job,'snapshot':self.raw})
        self.assertTrue(result['updated']);self.assertEqual(self.app.account_sync.state()['status'],'updated')
        self.assertFalse(self.app.gate.locked());self.assertNotIn('_ticket',self.app.account_sync.state())
    def test_automatic_update_replaces_manual_level_and_keeps_unobserved_items(self):
        identity=self.raw['growth']['memberCards'][0]['masterId']
        g=next(g for g in self.app.report['snapshot']['eligible']['members'] if g['id']==identity)
        level=g['level']-1
        self.app.revise({'format':'ournotes-team-up.cultivation-overrides/1','baseRevision':self.app.report['snapshot']['revision'],'changes':[{'kind':'members','id':identity,'fields':{'level':level}}]})
        items=copy.deepcopy(self.app.report['snapshot']['player']['bandItemFacts'])
        self.raw['growth']['bandItems']=None
        result=self.update();self.assertTrue(result['updated']);self.assertGreater(result['changes']['conflicts'],0)
        self.assertEqual(next(g['level'] for g in self.app.report['snapshot']['eligible']['members'] if g['id']==identity),1)
        actual=self.app.report['snapshot']['player']['bandItemFacts']
        self.assertEqual(actual['coverage'],items['coverage'])
        self.assertEqual({r['id']:r for r in actual['values']},{r['id']:r for r in items['values']})
    def test_wrong_region_and_offline_fixture_do_not_write(self):
        for field,value in [('region','JP'),('kind','offline_protocol_fixture')]:
            original=copy.deepcopy(self.raw);before=self.saved()
            self.raw['source'][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):self.update()
            self.unchanged(before);self.raw=original

    def test_cached_rematch_preserves_later_manual_level(self):
        self.raw['source']['clientVersion']='1.0.2'
        self.raw['growth']['supportCards'][0]['masterId']=99999999
        bad=copy.deepcopy(self.raw['growth']['memberCards'][0])
        bad.update(masterId=2,cardRank=0)
        self.raw['growth']['memberCards'].append(bad)
        result=self.update()
        self.assertEqual({(r['kind'],r['id']) for r in result['skipped']},{('members',2),('snaps',99999999)})
        identity=self.raw['growth']['memberCards'][0]['masterId']
        self.app.revise({'format':'ournotes-team-up.cultivation-overrides/1','baseRevision':self.app.report['snapshot']['revision'],
            'changes':[{'kind':'members','id':identity,'fields':{'level':2}}]})
        self.app.account_sync.handle('resume',{})
        self.assertEqual(next(r['level'] for r in self.app.report['snapshot']['eligible']['members'] if r['id']==identity),2)

    def test_automatic_write_failure_rolls_back_both_files(self):
        from local_app import cultivation
        original=cultivation.atomic;before=self.saved()
        def fail(path,value):
            if path==self.app.report_path:raise OSError('QA_SAVE_FAILURE')
            return original(path,value)
        with patch.object(cultivation,'atomic',side_effect=fail),self.assertRaises(ValueError):self.update()
        self.unchanged(before);self.assertIsNone(self.app.library_updates.pending)
    def test_stop_during_validation_never_late_commits(self):
        before=self.saved();job=self.app.account_sync.handle('begin',{});validate=self.app.validate
        calls=[]
        def stop(*args,**kwargs):
            value=validate(*args,**kwargs);calls.append(1)
            if len(calls)==2:self.app.account_sync.finish(job,'cancelled','OFFLINE_QA_CANCEL')
            return value
        with patch.object(self.app,'validate',side_effect=stop),self.assertRaises(ValueError):self.app.account_sync.handle('apply',{**job,'snapshot':self.raw})
        self.unchanged(before);self.assertFalse(self.app.gate.locked())
    def test_authorized_watch_waits_for_gate_then_applies_without_dialog(self):
        folder=self.home/'downloads';folder.mkdir();watch=self.app.export_watch;watch.thread=SimpleNamespace()
        watch.configure({'enabled':True,'consent':True,'folder':str(folder)})
        (folder/'ournotes-growth.json').write_text(json.dumps(self.raw),encoding='utf-8')
        watch.tick();watch.tick();identity=watch.state()['candidate']['id']
        self.app.gate.acquire()
        try:self.assertFalse(self.app.update_watched(identity));self.assertIsNotNone(watch.state()['candidate'])
        finally:self.app.gate.release()
        self.assertTrue(self.app.update_watched(identity));self.assertIsNone(watch.state()['candidate'])
        self.assertNotEqual(fingerprint(self.app.report),fingerprint(self.before))
    def test_selected_otonote_file_also_auto_saves_and_reopens(self):
        raw=(ROOT/'build/test/synthetic.json').read_text(encoding='utf-8-sig')
        before=self.saved()
        with self.assertRaisesRegex(ValueError,'版本'):
            self.app.update_files('apply',{'name':'otonote-personal-growth.json','text':raw})
        self.unchanged(before)
        # Simulate an export for the active fixture, keeping the real Master check.
        profile=json.loads(raw)
        parts=profile['inventory']['sourceReleaseId'].split('-')
        parts[-2]=self.app.catalog.data['provenance']['master']['version']
        profile['inventory']['sourceReleaseId']='-'.join(parts)
        result=self.app.update_files('apply',{'name':'otonote-personal-growth.json','text':json.dumps(profile)})
        self.assertTrue(result['updated']);expected=fingerprint(self.app.report)
        self.app.close();self.app.media.thread.join(2)
        self.app=Application(self.home,binary=EXE,worker_args=['--compute']);self.app.experimental=True
        self.assertEqual(fingerprint(self.app.report),expected)

    def test_repeated_raw_update_tracks_experience_and_level_together(self):
        self.seed_new_raw_cards()
        self.update()
        for group,kind,table,prefix in [('memberCards','members','MasterMemberCard','MemberCard'),('supportCards','snaps','MasterSupportCard','SupportCard')]:
            row=self.raw['growth'][group][0];identity=row['masterId']
            card=next(r for r in self.app.catalog.tables[table] if r['_id']==identity)
            threshold=next(r for r in self.app.catalog.tables['Master'+prefix+'Level'] if r['_group']==card['_'+prefix[0].lower()+prefix[1:]+'LevelGroup'] and r['_level']==2)
            row['exp']=threshold['_exp']
            with self.subTest(kind=kind):
                self.assertTrue(self.update()['updated'])
                saved=next(r for r in self.app.report['snapshot']['eligible'][kind] if r['id']==identity)
                self.assertEqual(saved['level'],2);self.assertEqual(saved['exp'],row['exp'])

    def test_native_sync_restores_observed_level_and_experience(self):
        self.seed_new_raw_cards();self.update();identity=self.raw['growth']['memberCards'][0]['masterId']
        request={'format':'ournotes-team-up.cultivation-overrides/1','baseRevision':self.app.report['snapshot']['revision'],
            'changes':[{'kind':'members','id':identity,'fields':{'level':2}}]}
        self.app.revise(request)
        job=self.app.account_sync.handle('begin',{})
        self.assertTrue(self.app.account_sync.handle('apply',{**job,'snapshot':self.raw})['updated'])
        row=next(r for r in self.app.report['snapshot']['eligible']['members'] if r['id']==identity)
        self.assertEqual(row['level'],1);self.assertEqual(row['exp'],0)
        original=next(r for r in self.app.report['facts']['eligible']['members'] if r['id']==identity)
        self.assertEqual(original['level'],1);self.assertEqual(original['exp'],0)

if __name__=='__main__':unittest.main()

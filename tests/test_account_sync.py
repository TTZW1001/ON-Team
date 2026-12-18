import copy,threading,unittest
from types import SimpleNamespace
from adapters.otonote import InputError
from local_app.account_sync import AccountSync
from research.growth_sync_adapter import MissingCardData

class AccountSyncTests(unittest.TestCase):
    def setUp(self):
        self.report={'snapshot':{'revision':'QA'}}
        def preview(value):
            self.app.library_updates.pending={'id':'qa-preview'}
            return {'id':'qa-preview','canCommit':False,'rawReview':{'records':[]}}
        self.app=SimpleNamespace(experimental=True,gate=threading.Lock(),lock=threading.RLock(),report=self.report,catalog=SimpleNamespace(data_sha='QA',sources={}),library_updates=SimpleNamespace(pending=None,preview=preview))
        self.sync=AccountSync(self.app)
    def tearDown(self):self.sync.close()
    def test_saved_cards_can_resume_with_active_data(self):
        self.app.report.update(source={'kind':'direct_game_read','sha256':'a'*64},
                               rawImport={'skipped':[{'kind':'members','id':74}]})
        self.app.catalog.cards={'members':{}}
        self.assertFalse(self.sync.state()['localMatch'])
        self.app.catalog.cards['members']['74']={}
        self.assertTrue(self.sync.state()['localMatch'])

    def test_auto_rematch_only_after_card_arrives_and_respects_undo(self):
        from unittest.mock import patch
        self.app.closing=False
        self.app.journal=SimpleNamespace(data={})
        self.report.update(source={'kind':'direct_game_read','sha256':'a'*64},
                           rawImport={'skipped':[{'kind':'members','id':74},{'kind':'snaps','id':91}]})
        self.app.catalog.cards={'members':{},'snaps':{}}
        def resolve():
            self.report['rawImport']['skipped']=self.report['rawImport']['skipped'][1:]
        with patch.object(self.sync,'rematch_saved',side_effect=resolve) as match:
            self.assertEqual(self.sync.auto_rematch(),0)
            self.app.catalog.cards['members']['74']={}
            self.assertEqual(self.sync.auto_rematch(),1)
            self.assertEqual(self.sync.auto_rematch(),0)
            self.app.journal.data['rematchDeclined']=True
            self.app.catalog.cards['snaps']['91']={}
            self.assertEqual(self.sync.auto_rematch(),0)
            match.assert_called_once()

    def test_auto_rematch_rejects_corrupt_saved_source(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as root:
            self.app.directory=Path(root)
            self.app.closing=False
            self.app.journal=SimpleNamespace(data={})
            self.app.catalog.cards={'members':{'74':{}}}
            self.report.update(source={'kind':'direct_game_read','sha256':'a'*64},
                               rawImport={'skipped':[{'kind':'members','id':74}]})
            saved=copy.deepcopy(self.report)
            (self.app.directory/'imports').mkdir()
            (self.app.directory/'imports'/('a'*64+'.json')).write_bytes(b'{}')
            self.assertEqual(self.sync.auto_rematch(),0)
            self.assertEqual(self.report,saved)

    def test_no_credentials_over_http_and_single_job_ticket(self):
        for value in ({'account':'offline@example.invalid'},{'password':'OFFLINE_ONLY'}):
            with self.assertRaises(InputError):self.sync.handle('begin',value)
        self.assertFalse(self.app.gate.locked())
        job=self.sync.handle('begin',{})
        with self.assertRaises(InputError):self.sync.handle('begin',{})
        self.assertNotIn('ticket',self.sync.state())
        with self.assertRaises(InputError):self.sync.handle('progress',{'id':job['id'],'ticket':'wrong','phase':'reading_growth'})
        self.assertTrue(self.app.gate.locked())
        self.sync.handle('stop',{**job,'cancelled':True});self.assertFalse(self.app.gate.locked())
    def test_readonly_preview_and_late_cancel_clear_only_owned_preview(self):
        before=copy.deepcopy(self.report);job=self.sync.handle('begin',{})
        self.sync.handle('progress',{**job,'phase':'reading_growth'})
        result=self.sync.handle('preview',{**job,'snapshot':{'format':'QA-only'}})
        self.assertFalse(result['canCommit']);self.assertEqual(self.report,before);self.assertFalse(self.app.gate.locked())
        self.sync.handle('stop',{**job,'cancelled':True});self.assertIsNone(self.app.library_updates.pending)
        job=self.sync.handle('begin',{});self.sync.handle('preview',{**job,'snapshot':{}})
        self.app.library_updates.pending={'id':'another-user-preview'}
        self.sync.handle('stop',{**job,'cancelled':True});self.assertEqual(self.app.library_updates.pending['id'],'another-user-preview')
    def test_changed_dataset_stops_and_releases_resources(self):
        job=self.sync.handle('begin',{});self.app.catalog.data_sha='changed'
        with self.assertRaises(InputError):self.sync.handle('preview',{**job,'snapshot':{}})
        self.assertEqual(self.sync.state()['status'],'failed');self.assertFalse(self.app.gate.locked())
    def test_missing_card_response_can_resume_after_data_update_without_authentication(self):
        original=self.app.library_updates.preview
        def missing(value):raise MissingCardData({'members':[71],'snaps':[]})
        self.app.library_updates.preview=missing
        job=self.sync.handle('begin',{});raw={'growth':{'memberCards':[{'masterId':71}]}}
        result=self.sync.handle('preview',{**job,'snapshot':raw})
        self.assertTrue(result['needsDataUpdate']);self.assertFalse(self.app.gate.locked())
        self.assertNotIn('_snapshot',self.sync.state());self.assertNotIn('growth',self.sync.state())
        self.app.catalog.data_sha='new-data';self.app.library_updates.preview=original
        preview=self.sync.handle('resume',{})
        self.assertEqual(preview['id'],'qa-preview');self.assertFalse(preview['canCommit'])
        self.assertNotIn('_snapshot',self.sync.job);self.assertFalse(self.app.gate.locked())
    def test_expired_or_edited_library_refuses_resume_and_credentials_are_not_accepted(self):
        def missing(value):raise MissingCardData({'members':[71],'snaps':[]})
        self.app.library_updates.preview=missing
        job=self.sync.handle('begin',{});self.sync.handle('preview',{**job,'snapshot':{}})
        with self.assertRaises(InputError):self.sync.handle('resume',{'password':'OFFLINE_ONLY'})
        self.report['snapshot']['revision']='edited'
        with self.assertRaises(InputError):self.sync.handle('resume',{})
        self.assertFalse(self.app.gate.locked());self.report['snapshot']['revision']='QA'
        self.sync.job['_started']-=601
        with self.assertRaises(InputError):self.sync.handle('resume',{})
        self.assertNotIn('_snapshot',self.sync.job)

    def test_resume_interprets_against_a_new_master(self):
        original=self.app.library_updates.preview
        def missing(value):raise MissingCardData({'members':[71],'snaps':[]})
        self.app.library_updates.preview=missing
        job=self.sync.handle('begin',{})
        self.sync.handle('preview',{**job,'snapshot':{}})
        self.app.catalog.sources['masterVersion']='changed'
        self.app.catalog.data_sha='new-data'
        self.app.library_updates.preview=original
        self.assertEqual(self.sync.handle('resume',{})['id'],'qa-preview')
        self.assertFalse(self.app.gate.locked())

if __name__=='__main__':unittest.main()

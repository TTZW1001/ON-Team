"""Bounded media behavior and real owned-card edits, no external network in tests."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import uuid
from adapters.otonote import InputError
from local_app.data import Catalog, ROOT
from local_app.media import MediaCache, png, reference
from local_app.server import Application
from local_app.resource import ComputeLease

BASE=ROOT/"build/test/p3b/tests"
FIXTURE=ROOT/"build/test/p3b/research/members.png"

class Scratch(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(parents=True,exist_ok=True);self.dir=BASE/uuid.uuid4().hex;self.dir.mkdir()
    def tearDown(self):
        self.dir.resolve().relative_to(BASE.resolve());shutil.rmtree(self.dir)

@unittest.skipUnless(FIXTURE.exists(),"generate the test PNG via prepare_tests.py")
class MediaTests(Scratch):
    def setUp(self):
        super().setUp();self.raw=FIXTURE.read_bytes();self.calls=[]
        self.ref=reference('/assets/intl/Assets/AddressableResources/MemberCard/21/member_thumbnail.png',
            {'releaseId':'r-f112d14267388ae15324','sourceId':'fixture-public-release'})
        def transport(ref):self.calls.append(ref['key']);return self.raw,{'etag':'fixture'}
        self.cache=MediaCache(self.dir,transport)
    def tearDown(self):
        self.cache.close();self.cache.thread.join(2);super().tearDown()
    def wait(self,ref=None):
        ref=ref or self.ref;deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            status,value=self.cache.get(ref)
            if status!=202:return status,value
            time.sleep(.02)
        self.fail('bounded cache worker did not finish')
    def test_card_preload_and_restart(self):
        from types import SimpleNamespace
        key=self.ref['key']
        card={'thumbnail':'/api/images/'+key}
        c=SimpleNamespace(cards={'members':{'1':card},'snaps':{'2':card}},media={key:self.ref})
        self.cache.preload(c)
        for _ in range(100):
            if self.cache.downloads:break
            time.sleep(.01)
        self.assertEqual(self.cache.downloads,1)
        self.cache.close();self.cache.thread.join(2)
        self.cache=MediaCache(self.dir,lambda _:self.fail('preload must reuse disk cache'))
        self.cache.preload(c)
        self.assertFalse(self.cache.warm)
        self.assertEqual(self.cache.get(self.ref),(200,self.raw))

    def test_actual_png_cached_and_reused_after_restart(self):
        self.assertEqual(png(self.raw),(384,512))
        self.assertEqual(self.wait(),(200,self.raw));self.assertEqual(self.wait(),(200,self.raw));self.assertEqual(len(self.calls),1)
        self.cache.close();self.cache.thread.join(2)
        self.cache=MediaCache(self.dir,lambda _:self.fail('cache hit must not download'))
        self.assertEqual(self.wait(),(200,self.raw))
        self.assertGreater(self.cache.stats()['bytes'],len(self.raw))
    def test_origin_and_thumbnail_only(self):
        identity={'releaseId':'r-f112d14267388ae15324','sourceId':'source'}
        for path in ['https://evil.example/member_thumbnail.png','/assets/jp/a_thumbnail.png','/assets/intl/../a_thumbnail.png','/assets/intl/full.png','/assets/intl/a_thumbnail.png?release=evil']:
            self.assertIsNone(reference(path,identity))
        self.assertIn('?release=r-',self.ref['url'])
    def test_bad_png_and_failed_source_do_not_retry_loop(self):
        with self.assertRaises(ValueError):png(self.raw[:-1])
        corrupt=bytearray(self.raw);corrupt[40]^=1
        with self.assertRaises(ValueError):png(bytes(corrupt))
        self.cache.transport=lambda _:(b'<html>not an image</html>',{})
        self.assertEqual(self.wait()[0],404)
        self.assertEqual(self.cache.get(self.ref)[0],404);self.assertEqual(self.cache.stats()['files'],0)
    def test_cache_tampering_is_rejected(self):
        self.wait();(self.dir/(self.ref['key']+'.png')).write_bytes(b'corrupt')
        self.assertEqual(self.wait(),(200,self.raw));self.assertEqual(len(self.calls),2)
    def test_same_artwork_reuses_verified_cache_during_release_change(self):
        self.wait()
        self.cache.close();self.cache.thread.join(2)
        new_identity={'releaseId':'r-00000000000000000002','sourceId':'next-public-release'}
        new_ref=reference('/assets/intl/Assets/AddressableResources/MemberCard/21/member_thumbnail.png',new_identity)
        attempted=threading.Event()
        def transport(_):
            attempted.set()
            raise urllib.error.URLError('temporary network failure')
        self.cache=MediaCache(self.dir,transport)
        self.assertEqual(self.cache.get(new_ref),(200,self.raw))
        self.assertTrue(attempted.wait(2))
        self.cache.thread.join(.05)
        self.assertEqual(self.cache.get(new_ref),(200,self.raw))
        other=reference('/assets/intl/Assets/AddressableResources/MemberCard/22/member_thumbnail.png',new_identity)
        self.assertEqual(self.cache.get(other)[0],202)
    def test_successful_new_release_retires_duplicate_artwork(self):
        self.wait()
        new_ref=reference('/assets/intl/Assets/AddressableResources/MemberCard/21/member_thumbnail.png',
            {'releaseId':'r-00000000000000000002','sourceId':'next-public-release'})
        self.assertEqual(self.cache.get(new_ref),(200,self.raw))
        deadline=time.monotonic()+2
        while self.cache.stats()['pending'] and time.monotonic()<deadline:time.sleep(.02)
        self.assertEqual(self.calls,[self.ref['key'],new_ref['key']])
        self.assertEqual(self.cache.stats()['files'],1)
        self.assertTrue((self.dir/(new_ref['key']+'.png')).is_file())
    def test_lru_total_size_and_clear_inflight_generation(self):
        self.cache.maximum=len(self.raw)+2048;self.wait()
        other=reference('/assets/intl/Assets/AddressableResources/MemberCard/22/member_thumbnail.png',self.ref)
        self.assertEqual(self.wait(other)[0],200)
        self.assertEqual(self.cache.stats()['files'],1);self.assertLessEqual(self.cache.stats()['bytes'],self.cache.maximum)
        started=threading.Event();release=threading.Event()
        def slow(_):started.set();release.wait(2);return self.raw,{}
        self.cache.transport=slow;self.cache.get(self.ref);self.assertTrue(started.wait(2))
        self.assertEqual(self.cache.clear()['bytes'],0);release.set()
        deadline=time.monotonic()+1
        while self.cache.pending and time.monotonic()<deadline:time.sleep(.02)
        self.cache.close();self.cache.thread.join(2)
        self.assertEqual(self.cache.stats()['bytes'],0)

class CultivationTests(Scratch):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):super().setUp();self.app=Application(self.dir)
    def tearDown(self):self.app.close();self.app.media.thread.join(2);super().tearDown()
    def edit(self,kind,identity,fields):
        return self.app.revise({'format':'ournotes-team-up.cultivation-overrides/1','baseRevision':self.app.report['snapshot']['revision'],
            'changes':[{'kind':kind,'id':identity,'fields':fields}]})
    def operation(self,name):return self.app.revise({'operation':name,'baseRevision':self.app.report['snapshot']['revision']})
    def test_member_all_fields_undo_redo_restore_restart_and_cache_invalidation(self):
        original=copy.deepcopy(self.app.report);sample=(ROOT/'build/test/synthetic.json').read_bytes()
        cache=self.dir/'cache'/'old.json';cache.write_text('{}')
        self.edit('members',21,{'level':60,'rank':2,'awake':4,'liveSkillLevel':2,'gekisouSkillLevel':2})
        self.assertFalse(cache.exists());self.assertIsNone(self.app.job)
        self.assertEqual(self.app.report['facts'],original['facts']);self.assertTrue(self.app.journal.info()['modified'])
        self.assertEqual(sample,(ROOT/'build/test/synthetic.json').read_bytes())
        saved=copy.deepcopy(self.app.report['snapshot']['eligible'])
        self.app.close();self.app.media.thread.join(2);self.app=Application(self.dir)
        self.assertEqual(saved,self.app.report['snapshot']['eligible'])
        self.operation('undo');self.assertEqual(self.app.report['snapshot']['eligible'],original['snapshot']['eligible'])
        self.operation('redo');self.assertEqual(self.app.report['snapshot']['eligible'],saved)
        self.operation('restore');self.assertFalse(self.app.journal.info()['modified'])
        self.assertEqual(len(self.app.journal.data['history']),4)
        self.assertNotEqual(original['snapshot']['revision'],self.app.report['snapshot']['revision'])
    def test_snap_levels_and_skills_follow_real_rank(self):
        self.edit('snaps',24,{'level':40,'rank':2})
        row=next(r for r in self.app.library()['cards']['snaps'] if r['growth']['id']==24)
        self.assertEqual(row['rules']['caps'][2],40)
        self.assertEqual([s['level'] for s in row['rules']['derivedSkills'][2]['normal']],[2])
        for field in ['awake','liveSkillLevel','gekisouSkillLevel']:
            with self.assertRaises(InputError):self.edit('snaps',24,{field:2})
    def test_invalid_caps_skills_unowned_and_stale_requests_preserve_journal(self):
        before=self.app.journal.path.read_bytes()
        for kind,identity,fields in [('members',21,{'level':71}),('members',21,{'awake':1}),('members',21,{'rank':999}),
                                     ('members',21,{'gekisouSkillLevel':999}),('members',21,{'level':True}),('members',99999,{'level':1}),('snaps',24,{'rank':1,'level':31})]:
            with self.assertRaises((InputError,ValueError)):self.edit(kind,identity,fields)
            self.assertEqual(before,self.app.journal.path.read_bytes())
        with self.assertRaises(InputError):self.app.revise({'operation':'restore','baseRevision':'stale'})
    def test_redo_branch_and_import_starts_new_baseline(self):
        self.edit('members',21,{'level':69,'awake':5});self.operation('undo');self.edit('members',21,{'level':68,'awake':5})
        self.assertFalse(self.app.journal.info()['canRedo'])
        self.app.import_account((ROOT/'build/test/synthetic.json').read_bytes(),False)
        self.assertFalse(self.app.journal.info()['modified']);self.assertFalse(self.app.journal.info()['canUndo'])
        self.assertEqual(self.app.journal.data['history'],[])
    def test_save_failure_leaves_old_journal_authoritative(self):
        before=self.app.journal.path.read_bytes();original=self.app.report['snapshot']['revision']
        import local_app.cultivation as module
        real=module.atomic
        def failing(path,value):
            if path==self.app.report_path:raise OSError('fixture disk failure')
            real(path,value)
        with patch.object(module,'atomic',side_effect=failing):
            with self.assertRaises(OSError):self.edit('members',21,{'level':69,'awake':5})
        self.assertEqual(before,self.app.journal.path.read_bytes());self.assertEqual(original,self.app.report['snapshot']['revision'])
    def test_search_gate_blocks_edit(self):
        self.app.gate.acquire()
        try:
            from local_app.server import BusyError
            with self.assertRaises(BusyError):self.edit('members',21,{'level':69,'awake':5})
        finally:self.app.gate.release()

if __name__=='__main__':unittest.main()

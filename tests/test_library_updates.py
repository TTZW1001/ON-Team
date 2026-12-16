"""Offline update scenarios use deliberate QA mutations, never game recommendations."""
import copy
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid
from adapters.otonote import InputError
from local_app.data import ROOT,Catalog
from local_app.resource import ComputeLease
from local_app.server import Application,OTONOTE
from local_app.library_updates import merge,digest
from local_app.export_watch import ExportWatch,folder_path,safe_read,signature

class Scratch(unittest.TestCase):
    def setUp(self):
        base=ROOT/"build/test/p4/library-update-tests";base.mkdir(parents=True,exist_ok=True)
        self.folder=base/uuid.uuid4().hex;self.folder.mkdir()
    def tearDown(self):
        self.folder.resolve().relative_to((ROOT/"build/test/p4/library-update-tests").resolve());shutil.rmtree(self.folder)

class MergeTests(Scratch):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        super().setUp();self.app=Application(self.folder/"state")
        self.profile=json.loads((ROOT/"build/test/synthetic.json").read_bytes())
        self.original=copy.deepcopy(self.app.report)
        self.member=next(c for c in self.app.report["snapshot"]["eligible"]["members"] if c["level"]>3)
    def tearDown(self):self.app.close();self.app.media.thread.join(2);super().tearDown()
    def preview(self,profile=None):
        return self.app.update_files("preview",{"text":json.dumps(profile or self.profile,ensure_ascii=False),"name":"QA-update.json"})
    def edit(self):
        c=self.member
        self.app.revise({"format":"ournotes-team-up.cultivation-overrides/1","baseRevision":self.app.report["snapshot"]["revision"],
            "changes":[{"kind":"members","id":c["id"],"fields":{"level":c["level"]-2}}]})
    def commit(self,p,**extra):return self.app.update_files("confirm",{"id":p["id"],"sameAccount":True,**extra})
    def test_preview_is_readonly_and_preserves_unlisted_cards(self):
        profile=copy.deepcopy(self.profile);identity=profile["inventory"]["supportCardIds"].pop();del profile["inventory"]["growth"][identity]
        before={f.name:f.read_bytes() for f in (self.folder/"state").glob("*.json")}
        p=self.preview(profile);self.assertEqual(p["retained"]["snaps"],1)
        self.assertEqual(before,{f.name:f.read_bytes() for f in (self.folder/"state").glob("*.json")})
        self.assertFalse((self.folder/"state/imports").exists())
        self.commit(p);self.assertEqual(self.app.report["counts"],self.original["counts"])
        self.assertEqual(len(self.app.report["snapshot"]["player"]["bandItemFacts"]["values"]),25)
    def test_manual_conflict_defaults_to_file_and_local_choice_is_explicit(self):
        self.edit();profile=copy.deepcopy(self.profile);identity=self.member["id"]
        profile["inventory"]["growth"][f"member-card-{identity}"]["level"]=self.member["level"]-1
        p=self.preview(profile);key=f"members:{identity}:level"
        row=next(r for r in p["rows"] if r["key"]==key);self.assertTrue(row["conflict"])
        self.commit(p,choices={key:"local"})
        self.assertEqual(next(r["level"] for r in self.app.report["snapshot"]["eligible"]["members"] if r["id"]==identity),self.member["level"]-2)
        self.assertEqual(next(r["level"] for r in self.app.journal.data["originalEligible"]["members"] if r["id"]==identity),self.member["level"]-1)
        self.commit(self.preview(profile))
        self.assertEqual(next(r["level"] for r in self.app.report["snapshot"]["eligible"]["members"] if r["id"]==identity),self.member["level"]-1)
    def test_undo_restores_previous_manual_journal_and_restart(self):
        self.edit();before=copy.deepcopy(self.app.journal.data);before_bytes=self.app.journal.path.read_bytes();p=self.preview();self.commit(p)
        self.assertTrue(self.app.account()["fileUpdateUndoable"])
        self.app.update_files("undo",{"baseRevision":self.app.report["snapshot"]["revision"]})
        self.assertEqual(self.app.report["snapshot"]["eligible"],before["currentReport"]["snapshot"]["eligible"])
        self.assertEqual(self.app.journal.data["history"],before["history"])
        self.assertEqual(self.app.journal.path.read_bytes(),before_bytes)
        self.app.close();self.app.media.thread.join(2);self.app=Application(self.folder/"state")
        self.assertEqual(self.app.report["snapshot"]["eligible"],before["currentReport"]["snapshot"]["eligible"])
    def test_failed_write_rolls_back_both_authoritative_files(self):
        p=self.preview();paths=[self.app.report_path,self.app.journal.path];before=[f.read_bytes() for f in paths]
        import local_app.cultivation as journal
        original=journal.atomic
        def fail(path,value):
            if path==self.app.report_path:raise OSError("QA simulated full disk")
            original(path,value)
        with patch.object(journal,"atomic",side_effect=fail):
            with self.assertRaises(InputError):self.commit(p)
        self.assertEqual(before,[f.read_bytes() for f in paths]);self.assertEqual(self.app.report,self.original)
        self.commit(p);self.assertTrue(self.app.account()["canUndoFileUpdate"])
    def test_stale_preview_wrong_account_and_bad_choices_cannot_commit(self):
        p=self.preview()
        with self.assertRaises(InputError):self.app.update_files("confirm",{"id":p["id"],"sameAccount":False})
        with self.assertRaises(InputError):self.commit(p,choices={"invented":"file"})
        self.edit()
        with self.assertRaisesRegex(InputError,"已经变化"):self.commit(p)
        self.assertFalse((self.folder/"state/imports").exists())
    def test_invalid_new_growth_and_busy_search_cannot_replace_library(self):
        profile=copy.deepcopy(self.profile);profile["inventory"]["growth"][f'member-card-{self.member["id"]}']["level"]=9999
        p=self.preview(profile);self.assertFalse(p["ready"])
        with self.assertRaises(InputError):self.commit(p)
        self.assertEqual(self.app.report,self.original)
        self.app.gate.acquire()
        try:
            from local_app.server import BusyError
            with self.assertRaises(BusyError):self.preview()
        finally:self.app.gate.release()
    def test_new_card_preview_uses_real_card_metadata_and_keeps_old(self):
        old=copy.deepcopy(self.original);removed=old["snapshot"]["eligible"]["snaps"].pop()
        old["facts"]["eligible"]["snaps"]=[r for r in old["facts"]["eligible"]["snaps"] if r["id"]!=removed["id"]]
        result,view=merge(old,self.original,self.app.catalog)
        self.assertEqual(view["added"]["snaps"],1);self.assertEqual(len(result["snapshot"]["eligible"]["snaps"]),self.original["counts"]["snaps"])
        row=next(r for r in view["rows"] if r["id"]==removed["id"])
        self.assertEqual(row["name"],self.app.catalog.cards["snaps"][str(removed["id"])]["name"])
    def test_original_bom_bytes_are_retained_and_cache_invalidated(self):
        raw=b'\xef\xbb\xbf'+json.dumps(self.profile,ensure_ascii=False).encode()
        p=self.app.update_files("preview",{"text":raw.decode("utf-8"),"name":"QA-BOM.json"})
        cache=self.app.directory/"cache/old.json";cache.write_text('{}')
        self.commit(p)
        self.assertEqual((self.app.directory/"imports"/(digest(raw)+".json")).read_bytes(),raw)
        self.assertFalse(cache.exists())
    @unittest.skipUnless(os.name=="nt","Windows default browser")
    def test_browser_only_opens_constant_public_url(self):
        with patch("local_app.server.os.startfile") as start:
            self.app.update_files("open-otonote",{"url":"https://untrusted.invalid/","password":"must not be used"})
            start.assert_called_once_with(OTONOTE)

class WatchTests(Scratch):
    def setUp(self):
        super().setUp();self.watch=ExportWatch();self.watch.thread=SimpleNamespace()
        self.raw=(ROOT/"build/test/synthetic.json").read_bytes()
    def tearDown(self):self.watch.close();super().tearDown()
    def enable(self):self.watch.configure({"enabled":True,"consent":True,"folder":str(self.folder)})
    def test_no_consent_no_reads_and_no_automatic_existing_import(self):
        (self.folder/"otonote-personal-growth.json").write_bytes(self.raw)
        with self.assertRaises(InputError):self.watch.configure({"enabled":True,"folder":str(self.folder)})
        self.enable()
        with patch("local_app.export_watch.safe_read",side_effect=AssertionError("existing export must not be read")):
            self.watch.tick();self.watch.tick()
        self.assertIsNone(self.watch.state()["candidate"])
    def test_new_stable_duplicate_detected_and_source_preserved(self):
        self.enable();file=self.folder/"otonote-personal-growth (1).json";file.write_bytes(self.raw)
        self.watch.tick();self.assertIsNone(self.watch.state()["candidate"])
        self.watch.tick();candidate=self.watch.state()["candidate"];self.assertEqual(candidate["name"],file.name)
        self.assertEqual(self.watch.selected(candidate["id"])["text"].encode(),self.raw)
        self.watch.acknowledge("not-this-file");self.assertIsNotNone(self.watch.state()["candidate"])
        self.watch.acknowledge(digest(self.raw));self.assertIsNone(self.watch.state()["candidate"])
        self.watch.configure({"enabled":False});self.assertIsNone(self.watch.state()["candidate"])
    def test_no_recursive_scan_arbitrary_json_temp_files_or_links(self):
        self.enable();(self.folder/"other.json").write_bytes(self.raw);(self.folder/"otonote-personal-growth.json.crdownload").write_bytes(self.raw)
        sub=self.folder/"nested";sub.mkdir();(sub/"otonote-personal-growth.json").write_bytes(self.raw)
        target=self.folder/"source.json";target.write_bytes(self.raw);os.link(target,self.folder/"otonote-personal-growth (2).json")
        with patch("local_app.export_watch.safe_read",side_effect=AssertionError("out of scope")):
            self.watch.tick();self.watch.tick()
        self.assertIsNone(self.watch.state()["candidate"])
    def test_changed_size_invalid_format_and_revoke_during_read(self):
        self.enable();file=self.folder/"otonote-personal-growth.json";file.write_bytes(b'{}')
        self.watch.tick();file.write_bytes(self.raw);self.watch.tick();self.assertIsNone(self.watch.state()["candidate"])
        def revoke(*args):self.watch.configure({"enabled":False});return self.raw
        with patch("local_app.export_watch.safe_read",side_effect=revoke):self.watch.tick()
        self.assertFalse(self.watch.state()["enabled"]);self.assertIsNone(self.watch.state()["candidate"])
    def test_unsafe_folders_changed_identity_and_oversize_rejected(self):
        values=['relative-folder',str(Path(self.folder.anchor)),r'\\server\share\Downloads',r'\\?\C:\Downloads',str(self.folder/'..')]
        for value in values:
            with self.subTest(value=value),self.assertRaises(InputError):folder_path(value)
        file=self.folder/"otonote-personal-growth.json";file.write_bytes(self.raw)
        sig=signature(file.stat());file.write_bytes(self.raw+b' ')
        with self.assertRaises(InputError):safe_read(self.folder,file.name,sig)
        file.write_bytes(b'not json')
        with self.assertRaises((ValueError,UnicodeError)):safe_read(self.folder,file.name,signature(file.stat()))
    def test_reparse_folders_and_oversize_files_are_not_read(self):
        with patch("local_app.export_watch.local_drive",return_value=False):
            with self.assertRaises(InputError):self.enable()
        with patch("local_app.export_watch.reparse",return_value=True):
            with self.assertRaises(InputError):self.enable()
        self.enable();file=self.folder/"otonote-personal-growth.json"
        with file.open("wb") as stream:stream.truncate(16*1024**2+1)
        with patch("local_app.export_watch.safe_read",side_effect=AssertionError("oversize file opened")):
            self.watch.tick();self.watch.tick()
        self.assertIsNone(self.watch.state()["candidate"])
        with self.assertRaises(InputError):safe_read(self.folder,file.name,signature(file.stat()))
    def test_locked_file_retries_are_bounded_and_stop_after_revocation(self):
        self.enable();file=self.folder/"otonote-personal-growth.json";file.write_bytes(self.raw)
        with patch("local_app.export_watch.safe_read",side_effect=OSError("QA browser lock")) as read:
            for _ in range(14):self.watch.tick()
            self.assertEqual(read.call_count,8)
            self.watch.configure({"enabled":False});self.watch.tick();self.assertEqual(read.call_count,8)

if __name__=="__main__":unittest.main()

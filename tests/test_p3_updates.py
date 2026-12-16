"""Real public fixtures stay private. Altered fixtures test rejection only, never recommendations."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
import uuid
from local_app.compatibility import validate_dataset
from local_app.data import Catalog, DATA, DATA_SHA, ROOT
from local_app.resource import ComputeLease
from local_app.server import Application
from local_app.timeline import RemoteClock, verify_event
from local_app.updates import Store, Updater, BUILD, IDENTITY, CLIENT, url, write_json

CURRENT=ROOT/"build/test/p3/research/current"

class CompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.base=json.loads(DATA.read_bytes())
    def test_actual_public_update_and_alias_evidence(self):
        self.assertTrue(validate_dataset(json.loads((CURRENT/"deck-data.json").read_bytes()),self.base)["ruleTablesUnchanged"])
        c=Catalog();song=next(s for s in c.songs if s["id"]==100001)
        self.assertIn("迷星叫",song["titles"]+song["phonetics"])
        self.assertIn("Mayoiuta",song["phonetics"])
        self.assertEqual(song["bandIds"],[1])
    def test_song_titles_prefer_localized_chinese_or_the_original(self):
        titles={song['id']:song for song in Catalog().songs}
        for music_id,name,original,search_alias in (
            (100055,'コハク','コハク','KOHAKU'),
            (100051,'エンプティパペット','エンプティパペット','Empty puppet'),
            (100052,'限界現實Survive天使','限界現実サバイブ天使','限界现实Survive天使'),
            (100054,'夢現妄想世界','夢現妄想世界','MUGEN MY WORLD'),
            (100097,'in my words','in my words','in my words'),
        ):
            with self.subTest(music_id=music_id):
                song=titles[music_id]
                self.assertEqual((song['name'],song['originalTitle']),(name,original))
                self.assertIn(search_alias,song['titles'])
    def test_invalid_model_client_schema_rule_enum_are_rejected(self):
        for kind in ["model","client","schema","rule","enum","region"]:
            with self.subTest(kind=kind):
                d=copy.deepcopy(self.base)
                if kind=="model":d["provenance"]["deck"]["sourceSha256"]="unknown"
                elif kind=="client":d["provenance"]["client"]["versionCode"]=False
                elif kind=="schema":d["master"]["MasterLiveMusic"]["columns"].append("unknown")
                elif kind=="rule":d["master"]["MasterLiveMusicBoostBonus"]["rows"][0][1]=999
                elif kind=="enum":
                    t=d["master"]["MasterEvent"];t["rows"][0][t["columns"].index("_eventType")]=False
                else:d["provenance"]["region"]="jp"
                with self.assertRaises(ValueError):validate_dataset(d,self.base)
    def test_bad_boost_never_coerced(self):
        c=Catalog();p={"goal":"pt","musicId":100001,"scoreId":10000100,"eventId":3,"budgetMs":3000}
        for bad in [-1,11,1.5,True,"1",None]:
            with self.assertRaises(ValueError):c.normalize(dict(p,boost=bad))
        self.assertEqual(c.normalize(p)["boost"],0)
    def test_https_allowlist(self):
        for bad in ["http://haneoka.org/a","https://haneoka.org.evil/a","https://user:password@haneoka.org/a","https://haneoka.org:8443/a"]:
            with self.assertRaises(ValueError):url(bad)
    def test_chart_columns_are_validated(self):
        d=copy.deepcopy(self.base);d["charts"][0]["notes"]["timeMs"].pop()
        with self.assertRaises(ValueError):validate_dataset(d,self.base)

class TimelineTests(unittest.TestCase):
    def test_offline_never_uses_local_wall_clock(self):
        c=RemoteClock()
        with patch("time.time",return_value=0):self.assertEqual(c.classify(100,200),"unknown")
    def test_verified_clock_boundaries_and_expiration(self):
        with patch("local_app.timeline.time.monotonic",return_value=10):
            c=RemoteClock();c.observe({"Date":"Fri, 23 Oct 2026 01:10:29 GMT"},IDENTITY,.1)
            now=c.now()
            self.assertEqual(c.classify(now-10000,now+10000),"current")
            self.assertEqual(c.classify(now+10000,now+20000),"future")
            self.assertEqual(c.classify(now-20000,now-10000),"history")
            self.assertEqual(c.classify(now,now+10000),"uncertain")
        with patch("local_app.timeline.time.monotonic",return_value=3611):self.assertIsNone(c.now())
    def test_stale_http_clock_rejected(self):
        with self.assertRaises(ValueError):RemoteClock().observe({"Date":"Fri, 23 Oct 2026 01:10:29 GMT","Age":"9000"},IDENTITY,.1)
    def test_event_window_uses_master_and_checks_order(self):
        row=Catalog().tables['MasterEvent'][2]
        self.assertEqual(verify_event(row)['start'],'2026/10/18 10:00:00 UTC+08:00')
        with self.assertRaises(ValueError):verify_event({**row,'_endAt':row['_startAt']})

@unittest.skipUnless((CURRENT/"deck-data.json").exists(),"private real public fixture not downloaded")
class TransactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lease=ComputeLease();cls.lease.__enter__()
        cls.base=ROOT/"build/test/p3/tests";cls.base.mkdir(exist_ok=True)
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.dir=self.base/uuid.uuid4().hex;self.dir.mkdir();self.app=Application(self.dir)
    def tearDown(self):
        self.app.close();self.dir.resolve().relative_to(self.base.resolve());shutil.rmtree(self.dir)
    def transport(self,address,maximum):
        identity=ROOT/"build/test/p3/research/haneoka-identity.json"
        if address==BUILD or address.startswith(BUILD+'?clock='):path=CURRENT/"music-build.json"
        elif address==IDENTITY:path=identity
        elif address==CLIENT:path=CURRENT/"game-client-manifest.json"
        elif "/team-builder/" in address:path=CURRENT/"team-builder.json"
        elif address.endswith("manifest.json"):path=CURRENT/"replay-manifest.json"
        elif address.endswith("deck-data.json"):path=CURRENT/"deck-data.json"
        else:raise AssertionError(address)
        ident=json.loads(identity.read_bytes())
        headers={"Date":"Fri, 23 Oct 2026 01:10:29 GMT","x-haneoka-release-id":ident["releaseId"],"x-haneoka-source-id":ident["sourceId"]}
        return path.read_bytes(),headers,.1
    def updater(self,transport=None):
        self.app.updater=Updater(self.app,self.app.store,transport or self.transport);return self.app.updater
    def test_actual_update_preserves_cultivation_and_restarts(self):
        facts=copy.deepcopy(self.app.report["facts"]);growth=copy.deepcopy(self.app.report["snapshot"]["eligible"])
        u=self.updater();u.run();self.assertEqual(u.state()["phase"],"updated",u.state())
        self.assertEqual(self.app.catalog.sources["masterVersion"],"7056553fc79b23a582c47360ffaa74d3")
        self.assertEqual(self.app.report["facts"],facts);self.assertEqual(self.app.report["snapshot"]["eligible"],growth)
        self.assertEqual(self.app.catalog_view()["defaultEventId"],3)
        self.assertEqual([e["status"] for e in self.app.catalog_view()["events"]],["history","history","current"])
        self.assertTrue(self.app.validation["ready"])
        self.assertEqual({o['count'] for o in self.app.catalog.challenge_options},self.app.catalog.challenge_counts)
        self.assertTrue(all(e['challengeSupported'] and e['challengeSongs'] for e in self.app.catalog.events))
        challenge_before=copy.deepcopy(self.app.catalog_view()['challengeOptions'])
        self.app.close();self.app=Application(self.dir)
        self.assertNotEqual(self.app.catalog.data_sha,DATA_SHA)
        self.assertEqual(self.app.catalog_view()['challengeOptions'],challenge_before)
        self.assertFalse(self.app.updater.clock.state()["verified"]) # old Date never replayed as live time
        u=self.updater();u.run();self.assertEqual(u.state()["phase"],"current")
    def test_corrupt_download_keeps_old_account_and_pointer(self):
        before=copy.deepcopy(self.app.report)
        def bad(address,maximum):
            raw,h,t=self.transport(address,maximum)
            return (raw+b" " if address.endswith("deck-data.json") else raw),h,t
        u=self.updater(bad);u.run();self.assertEqual(u.state()["phase"],"retained")
        self.assertIn("摘要",u.state()["details"]);self.assertEqual(self.app.catalog.data_sha,DATA_SHA)
        self.assertEqual(self.app.report,before);self.assertFalse((self.app.store.root/"active.json").exists())
    def test_first_run_public_preparation_has_no_account_and_does_not_activate(self):
        from types import SimpleNamespace
        before=self.app.report_path.read_bytes()
        public=SimpleNamespace(catalog=self.app.catalog) # intentionally no report or native-validation bypass
        u=Updater(public,self.app.store,self.transport,catalog_only=True);u.run()
        self.assertEqual(u.state()["phase"],"prepared",u.state())
        self.assertIsNotNone(u.prepared)
        self.assertEqual(u.prepared.sources["masterVersion"],"7056553fc79b23a582c47360ffaa74d3")
        self.assertFalse((self.app.store.root/"active.json").exists())
        self.assertEqual(before,self.app.report_path.read_bytes())
    def test_cross_source_race_and_region_are_not_enabled(self):
        def bad(address,maximum):
            raw,h,t=self.transport(address,maximum)
            if address==CLIENT:h["x-haneoka-release-id"]="r-other"
            return raw,h,t
        u=self.updater(bad);u.run();self.assertEqual(u.state()["phase"],"retained")
        self.assertIn("切换版本",u.state()["details"])
    def test_native_rejection_does_not_commit(self):
        with patch.object(self.app,"validate",side_effect=RuntimeError("native incompatible")):
            u=self.updater();u.run()
        self.assertEqual(u.state()["phase"],"retained");self.assertEqual(self.app.catalog.data_sha,DATA_SHA)
        self.assertFalse((self.app.store.root/"active.json").exists())
    def test_pointer_save_failure_restores_account(self):
        before=copy.deepcopy(self.app.report)
        with patch.object(self.app.store,"commit",side_effect=OSError("test disk failure")):
            u=self.updater();u.run()
        self.assertEqual(u.state()["phase"],"retained")
        self.assertEqual(self.app.report,before);self.assertEqual(json.loads(self.app.report_path.read_bytes()),before)
        self.assertEqual(self.app.catalog.data_sha,DATA_SHA)
    def test_native_guard_independently_refuses_rule_changes(self):
        from types import SimpleNamespace
        data=json.loads(DATA.read_bytes());data["master"]["MasterLiveMusicBoostBonus"]["rows"][0][1]=999
        path=self.dir/"invalid-rules.json";path.write_text(json.dumps(data),encoding="utf-8")
        messages=[]
        with self.assertRaises(RuntimeError):
            self.app.execute(self.app.report,{"operation":"validate"},messages.append,catalog=SimpleNamespace(path=path),wall=10)
        self.assertTrue(any("未审核规则表" in m.get("message","") for m in messages))
    def test_commit_waits_for_search_gate(self):
        self.app.gate.acquire();u=self.updater();u.check()
        import time
        deadline=time.monotonic()+10
        while time.monotonic()<deadline and u.state()["phase"]!="waiting":time.sleep(.05)
        self.assertEqual(u.state()["phase"],"waiting");self.assertEqual(self.app.catalog.data_sha,DATA_SHA)
        self.assertIsNone(self.app.process)
        self.app.gate.release();u.thread.join(10)
        self.assertFalse(u.thread.is_alive());self.assertEqual(u.state()["phase"],"updated")
    def test_corrupt_active_bundle_falls_back_to_reviewed_base(self):
        u=self.updater();u.run();self.assertEqual(u.state()["phase"],"updated")
        self.app.catalog.path.write_bytes(b"corrupt")
        restored=self.app.store.load();self.assertEqual(restored.data_sha,DATA_SHA)
        self.assertIsNotNone(self.app.store.recovery)
    def test_native_fixed_boost_and_rounding(self):
        results=[]
        for boost in [0,1]:
            messages=[]
            self.app.execute(self.app.report,{"operation":"fixed","members":[21,22,23,24,25],"snaps":[21,22,23,24,25],
                "goal":"pt","musicId":100001,"scoreId":10000100,"eventId":3,"budgetMs":3000,"boost":boost},messages.append,wall=15)
            result=next(m for m in messages if m["type"]=="result");results.append(result)
        a,b=[r["teams"][0] for r in results]
        self.assertEqual(a["power"],84259);self.assertEqual(a["meanScore"],b["meanScore"])
        self.assertEqual(a["estimatedPt"],31);self.assertGreater(b["estimatedPt"],a["estimatedPt"])
        self.assertNotEqual(b["estimatedPt"],a["estimatedPt"]*5) # native per-order integer rounding, never post-multiply UI output
        (ROOT/"build/test/p3/boost-fixed.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__=="__main__":unittest.main()

"""Real API lifecycle tests. One test server, one bounded native worker at a time."""
import copy
import http.client
import json
from pathlib import Path
import shutil
import threading
import time
import unittest
import uuid
import os
import sys
import subprocess
import psutil
from http.server import ThreadingHTTPServer
from adapters.cultivation import apply_overrides, FORMAT
from adapters.otonote import InputError
from local_app.data import Catalog, ROOT
from local_app.resource import ComputeLease, WorkerJob
from local_app.server import Application, Handler

@unittest.skipUnless((ROOT/"target/release/ON-Team.exe").exists(),"build P2 worker first")
class ApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lease=ComputeLease();cls.lease.__enter__()
        cls.base=(ROOT/"build/test/p2/tests").resolve();cls.base.mkdir(parents=True,exist_ok=True)
        cls.directory=cls.base/uuid.uuid4().hex;cls.directory.mkdir()
        cls.app=Application(cls.directory)
        cls.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        cls.server.authority=f"127.0.0.1:{cls.server.server_port}";cls.server.app=cls.app
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.evidence=[]
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.app.close();cls.thread.join()
        (ROOT/"build/test/p2/api-verification.json").write_text(json.dumps(cls.evidence,ensure_ascii=False,indent=2),encoding="utf-8")
        cls.directory.resolve().relative_to(cls.base)
        shutil.rmtree(cls.directory)
        cls.lease.__exit__()
    def request(self,path,body=None,headers=None):
        connection=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=12)
        h={"Content-Type":"application/json","X-Local-Token":self.app.token}
        h.update(headers or {})
        connection.request("GET" if body is None else "POST",path,body=None if body is None else json.dumps(body),headers=h)
        response=connection.getresponse();raw=response.read();status=response.status;connection.close()
        return status,json.loads(raw) if raw and raw[:1] in [b"{",b"["] else raw
    def wait_job(self,limit=35):
        deadline=time.monotonic()+limit;phases=set()
        while time.monotonic()<deadline:
            code,state=self.request("/api/state");self.assertEqual(code,200)
            job=state["job"];phases.add(job["phase"])
            if job["status"]!="running":return job,phases
            time.sleep(.08)
        self.app.cancel(self.app.job["id"]);self.fail("worker exceeded lifecycle test deadline")
    def test_01_real_catalog_only_and_default_account(self):
        code,catalog=self.request("/api/catalog");self.assertEqual(code,200)
        self.assertEqual(len(catalog["songs"]),90);self.assertEqual(len(catalog["events"]),3)
        self.assertEqual(sum(len(s["difficulties"]) for s in catalog["songs"]),360)
        hard=next(d for s in catalog["songs"] if s["id"]==100001 for d in s["difficulties"] if d["name"]=="HARD")
        self.assertEqual(hard["level"],20) # actual Master, not the catalog site's 20.5 estimate
        self.assertTrue(self.app.validation["ready"])
        self.assertEqual(self.app.account()["counts"],{"members":52,"snaps":55})
        for parameters in [{"goal":"pt","musicId":999,"scoreId":999,"eventId":3,"budgetMs":3000},
                           {"goal":"pt","musicId":100001,"scoreId":10000100,"eventId":3,"budgetMs":True},
                           {"goal":"pt","musicId":100001,"scoreId":10000100,"eventId":3,"budgetMs":3000,"mode":"challenge"}]:
            self.assertEqual(self.request("/api/jobs",parameters)[0],400)
    def test_02_local_access_boundary(self):
        with self.assertRaises(RuntimeError):
            with ComputeLease():pass
        for headers in [{"Host":"invalid.example"},{"Origin":"https://invalid.example"},{"X-Local-Token":"invalid"}]:
            self.assertEqual(self.request("/api/jobs",{},headers)[0],403)
        self.assertEqual(self.request("/../../.gitignore")[0],404)
    def test_03_unknown_instruments_require_explicit_confirmation(self):
        original=json.loads((ROOT/"build/test/synthetic.json").read_bytes())
        # A changed source must NOT inherit P1's original manual item confirmation.
        original["inventory"]["growth"]["member-card-21"]["skillLevel"]=2
        upload={"text":json.dumps(original,ensure_ascii=False)}
        code,result=self.request("/api/import",upload);self.assertEqual(code,200)
        self.assertEqual(len(result["unknownItems"]),20);self.assertFalse(result["account"]["validation"]["ready"])
        self.assertEqual(self.request("/api/jobs",{"goal":"pt","musicId":100001,"scoreId":10000100,"eventId":3,"budgetMs":3000})[0],400)
        code,result=self.request("/api/import",dict(upload,confirmUnowned=True));self.assertEqual(code,200)
        self.assertTrue(result["account"]["validation"]["ready"])
        self.assertEqual(next(m for m in self.app.report["snapshot"]["eligible"]["members"] if m["id"]==21)["liveSkillLevel"],2)
        code,_=self.request("/api/import",{"text":(ROOT/"build/test/synthetic.json").read_text(encoding="utf-8")})
        self.assertEqual(code,200);self.assertTrue(self.app.validation["ready"])
    def test_04_manual_extension_revalidates_and_never_changes_source_facts(self):
        before=copy.deepcopy(self.app.report)
        patch={"format":FORMAT,"baseRevision":before["snapshot"]["revision"],
               "changes":[{"kind":"members","id":21,"fields":{"level":69,"awake":5}}]}
        code,result=self.request("/api/cultivation",patch);self.assertEqual(code,200)
        self.assertEqual(self.app.report["facts"],before["facts"])
        self.assertEqual(next(m for m in result["account"]["growth"]["members"] if m["id"]==21)["level"],69)
        patch["baseRevision"]=result["account"]["revision"];patch["changes"][0]["fields"]["level"]=999999
        self.assertEqual(self.request("/api/cultivation",patch)[0],400)
        self.assertEqual(self.request("/api/cultivation",dict(patch,baseRevision="stale"))[0],400)
        self.request("/api/import",{"text":(ROOT/"build/test/synthetic.json").read_text(encoding="utf-8")})
    def test_05_three_real_goals_and_cache(self):
        for goal in ["power","score","pt"]:
            parameters={"goal":goal,"musicId":100001,"scoreId":10000100,"eventId":3,"budgetMs":3000}
            code,job=self.request("/api/jobs",parameters);self.assertEqual(code,200)
            self.assertEqual(self.request("/api/jobs",parameters)[0],409)
            self.assertEqual(self.request("/api/import",{"text":"{}"})[0],409)
            job,phases=self.wait_job()
            self.assertEqual(job["status"],"completed",job.get("error"))
            self.assertGreater(len(job["result"]["teams"]),0)
            for team in job["result"]["teams"]:
                self.assertEqual(len(team["members"]),5);self.assertEqual(len(team["snaps"]),5)
                self.assertEqual(team["leaderId"],team["members"][2])
                for key in ["power","meanScore","estimatedPt","eventBonusPercent"]:self.assertIsNotNone(team[key])
            self.assertEqual(self.app.process,None)
            self.evidence.append({"goal":goal,"status":job["status"],"search":job["search"],
                                  "teams":job["result"]["teams"],"metrics":job["metrics"],"observedPhases":sorted(phases)})
            code,cached=self.request("/api/jobs",parameters)
            self.assertEqual(code,200);self.assertTrue(cached["cacheHit"])
            self.assertEqual(cached["result"],job["result"])
            self.assertEqual(cached["search"]["optimality"],job["search"]["optimality"])
    def test_06_cancellation_and_restart(self):
        parameters={"goal":"pt","musicId":100002,"scoreId":10000200,"eventId":1,"budgetMs":30000}
        code,job=self.request("/api/jobs",parameters);self.assertEqual(code,200)
        # Status polling must remain responsive while the child uses its own CPU core.
        start=time.monotonic();self.request("/api/state");self.assertLess(time.monotonic()-start,.5)
        self.request("/api/cancel",{"id":job["id"]});ended,_=self.wait_job(5)
        self.assertEqual(ended["status"],"cancelled");self.assertIsNone(ended["result"])
        self.assertIsNone(self.app.process)
        code,again=self.request("/api/jobs",parameters);self.assertEqual(code,200);self.assertFalse(again["cacheHit"])
        self.request("/api/cancel",{"id":again["id"]});self.wait_job(5)
        self.evidence.append({"cancelledWorkerEnded":True,"cancelledOutputCached":False,"otherSongAndEventAccepted":True})

class ManualBoundaryTests(unittest.TestCase):
    def test_manual_extension_rejects_unowned_identity_and_defaults(self):
        report=json.loads((ROOT/"build/baseline/local/personal-growth.bound.json").read_bytes())
        for change in [{"kind":"members","id":99999,"fields":{"level":1}},
                       {"kind":"members","id":21,"fields":{"level":None}},
                       {"kind":"members","id":21,"fields":{"level":True}},
                       {"kind":"snaps","id":21,"fields":{"owned":True}}]:
            with self.assertRaises(InputError):apply_overrides(report,{"format":FORMAT,"baseRevision":report["snapshot"]["revision"],"changes":[change]})

    @unittest.skipUnless(os.name=="nt","Windows Job Object")
    def test_windows_job_handle_closure_terminates_worker(self):
        process=psutil.Popen([getattr(sys,"_base_executable",sys.executable),"-c","import time;time.sleep(30);print('finished')"],
                             stdout=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            start=time.monotonic()
            job=WorkerJob(process.pid);job.close()
            process.wait(timeout=3)
            self.assertLess(time.monotonic()-start,3)
            self.assertIsNotNone(process.poll())
            self.assertEqual(process.stdout.read(),b"") # killed before finishing, regardless of Windows exit code
        finally:
            if process.poll() is None:process.kill();process.wait(timeout=3)
            if process.stdout:process.stdout.close()

if __name__=="__main__":unittest.main()

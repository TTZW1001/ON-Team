"""Real public historical content; adversarial releases are test-only mutations."""
import json
import copy
from pathlib import Path
import shutil
import uuid
import unittest
from unittest.mock import patch
from local_app.data import Catalog,ROOT
from local_app.onboarding import SetupError,item_questions
from local_app.reviewed import select_for_import,FILES,MASTER
from local_app.updates import Store,Updater
from local_app.desktop import copy_bundle
from types import SimpleNamespace

class ReviewedImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.public=ROOT/"build/test/p3/research/current"
        # Only adjust fixture provenance to reproduce the newer real release mismatch.
        cls.profile=json.loads((ROOT/"build/test/synthetic.json").read_bytes())
        cls.profile["inventory"]["sourceReleaseId"]="global-prod-remote-1-0-6-701-300eb568-b5e096e9-"+MASTER+"-c36f0a443de16"
        cls.raw=json.dumps(cls.profile,ensure_ascii=False).encode()
    def setUp(self):
        base=ROOT/"build/test/p4/tests";base.mkdir(parents=True,exist_ok=True)
        self.temp=base/uuid.uuid4().hex;self.temp.mkdir()
        self.addCleanup(self.cleanup)
        self.store=Store(self.temp/"datasets");self.calls=[]
    def cleanup(self):
        self.temp.resolve().relative_to((ROOT/"build/test/p4/tests").resolve())
        shutil.rmtree(self.temp)
    def transport(self,address,maximum):
        name=next(name for name,v in FILES.items() if v[0]==address)
        self.calls.append(name)
        path=self.public/("team-builder.json" if name=="metadata.json" else name)
        return path.read_bytes(),{},0
    def test_reproduces_old_baseline_rejection_then_selects_exact_reviewed_history(self):
        with self.assertRaisesRegex(ValueError,"卡库版本"):Catalog().prepare(self.raw)
        catalog,historical=select_for_import(self.raw,self.store,self.transport)
        self.assertTrue(historical);self.assertEqual(catalog.data["provenance"]["master"]["version"],MASTER)
        report,_=catalog.prepare(self.raw)
        self.assertEqual(sum(len(g["items"]) for g in item_questions(report,catalog)),20)
        self.assertEqual(len(self.calls),3)
        again,_=select_for_import(self.raw,self.store,lambda *a: self.fail("cache must work offline"))
        self.assertEqual(again.data_sha,catalog.data_sha)
        target=self.temp/"copy";copy_bundle(catalog.path.parent,target)
        self.assertEqual(Catalog(target).data_sha,catalog.data_sha)
    def test_damaged_download_does_not_activate_or_leave_staging(self):
        def damaged(address,maximum):
            raw,h,t=self.transport(address,maximum)
            return raw+b" ",h,t
        with self.assertRaises(SetupError):select_for_import(self.raw,self.store,damaged)
        self.assertFalse((self.store.root/"active.json").exists())
        self.assertEqual(list(self.store.root.iterdir()),[])
    def test_unknown_release_is_not_guessed_and_does_not_download(self):
        profile=copy.deepcopy(self.profile);profile["inventory"]["sourceReleaseId"]=profile["inventory"]["sourceReleaseId"].replace(MASTER,"f"*32)
        with self.assertRaisesRegex(SetupError,"等待工具更新"):
            select_for_import(json.dumps(profile).encode(),self.store,lambda *a:self.fail("unknown version downloaded"))
    def test_missing_historical_network_can_retry(self):
        with self.assertRaises(OSError):select_for_import(self.raw,self.store,lambda *a:(_ for _ in ()).throw(OSError("offline")))
        self.assertFalse((self.store.root/"active.json").exists())
        catalog,_=select_for_import(self.raw,self.store,self.transport)
        self.assertEqual(self.store.load().data_sha,catalog.data_sha)
    def test_invalid_resource_identity_rejected_before_large_downloads(self):
        build=json.loads((self.public/"music-build.json").read_bytes());build["inputs"]["resourceVersion"]="invalid/test-only"
        calls=[]
        def transport(address,maximum):
            calls.append(address)
            return json.dumps(build).encode(),{"Date":"Fri, 23 Oct 2026 01:10:29 GMT"},0
        update=Updater(SimpleNamespace(catalog=Catalog()),self.store,transport,catalog_only=True)
        update.run()
        self.assertIsNone(update.prepared);self.assertEqual(len(calls),1)
        self.assertIn("公开资源版本格式不支持",update.state()["details"])
        self.assertIsNotNone(update.clock.now()) # current-event clock is not a rule acceptance

if __name__=="__main__":unittest.main()

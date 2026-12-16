"""Desktop migration safety: no game data or credentials are bundled for these tests."""
import hashlib
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
import uuid
from local_app import desktop
from local_app.data import ROOT
from adapters.otonote import InputError

class DesktopSafetyTests(unittest.TestCase):
    def setUp(self):
        self.base=(ROOT/"build/test/p4/tests").resolve();self.base.mkdir(parents=True,exist_ok=True)
        self.folder=self.base/uuid.uuid4().hex;self.folder.mkdir()
    def tearDown(self):
        self.folder.resolve().relative_to(self.base);shutil.rmtree(self.folder)
    def test_hash_failure_rejects_valid_json(self):
        with self.assertRaisesRegex(ValueError,"摘要"):
            desktop.checked(b'{"valid":"but changed"}',"0"*64,1000)
    def test_cold_download_verifies_required_files_without_optional_readings(self):
        original=desktop.P1
        def transport(address,maximum):
            name="deck-data.json" if address.endswith("deck-data.json") else "team-builder.json"
            return (original/"public"/name).read_bytes(),{},0
        app=desktop.Desktop(self.folder,Path("unused.exe"))
        with patch.object(desktop,"P1",self.folder/"baseline"),patch.object(desktop,"download",side_effect=transport),patch.object(desktop,"Updater") as updater,patch.object(desktop.urllib.request,"build_opener") as opener:
            opener.return_value.open.side_effect=OSError("optional reading offline")
            updater.return_value.prepared=None;updater.return_value.state.return_value={"message":"offline"}
            app.baseline()
        self.assertEqual(desktop.hashlib.sha256((self.folder/"baseline/public/deck-data.json").read_bytes()).hexdigest(),desktop.DATA_SHA)
        self.assertFalse((self.folder/"state").exists())
    def test_limit_and_invalid_json_fail_closed(self):
        for raw,maximum in [(b'123',2),(b'not json',100)]:
            with self.assertRaises(ValueError):desktop.checked(raw,hashlib.sha256(raw).hexdigest(),maximum)
    def test_existing_profile_is_not_overwritten(self):
        app=desktop.Desktop(self.folder,Path("unused.exe"))
        existing=self.folder/"state";existing.mkdir();sentinel=existing/"keep.txt";sentinel.write_text("personal",encoding="utf-8")
        stage=self.folder/("staging-"+uuid.uuid4().hex);stage.mkdir()
        with self.assertRaises(InputError):app.publish(stage)
        self.assertEqual(sentinel.read_text(encoding="utf-8"),"personal");self.assertTrue(stage.exists())
    def test_missing_source_does_not_initialize_an_example(self):
        app=desktop.Desktop(self.folder,Path("unused.exe"))
        with self.assertRaises(InputError):app.migrate(str(self.folder/"not-a-p3-project"))
        self.assertFalse((self.folder/"state").exists());self.assertIsNone(app.app)
    def test_cleanup_refuses_user_directory(self):
        with self.assertRaises(ValueError):desktop.remove_stage(self.folder,self.folder)
        self.assertTrue(self.folder.exists())
    def test_recognized_files_only_no_credentials_or_images(self):
        source=ROOT/"local_app/desktop.py"
        # A deliberately placed credential neighbor must never be read by migration.
        project=self.folder/"source";state=project/"artifacts/p2/state";state.mkdir(parents=True)
        report={"source":{"sha256":"source"}};(state/"account.json").write_text(json.dumps(report))
        (state/"SDK-secret.xml").write_text("must not migrate")
        (state/"login-token.json").write_text("must not migrate")
        home=self.folder/"target";home.mkdir();app=desktop.Desktop(home,Path("unused.exe"));copies=[]
        def inspect(stage):
            copies.extend(str(f.relative_to(stage)) for f in stage.rglob("*") if f.is_file())
        with patch.object(app,"baseline"),patch.object(app,"publish",side_effect=inspect):app.migrate(str(project))
        self.assertEqual(set(copies),{"account.json","migration.json"})
        self.assertTrue((state/"SDK-secret.xml").is_file())
    def test_both_profile_aliases_preserve_history_and_preferences(self):
        import os
        from local_app.preferences import Preferences
        for alias,legacy in [('daily','org.ournotes.teamup.experimental.import'),('stable','org.ournotes.teamup')]:
            source=self.folder/legacy
            state=source/'state'
            (state/'cultivation-history').mkdir(parents=True)
            names=['account.json','cultivation.json','cultivation-history/qa.json','imports/'+'a'*64+'.json','library-update-history/'+'b'*32+'.json']
            for name in names:
                (state/name).parent.mkdir(exist_ok=True)
                (state/name).write_bytes(b'{"synthetic":true}')
            Preferences(source/'preferences.json').save({'theme':'dark','selection':{'mode':'free'}})
            target=self.folder/alias
            target.mkdir()
            app=desktop.Desktop(target,Path('unused.exe'))
            def verify(stage):
                for name in names:self.assertEqual((stage/name).read_bytes(),(state/name).read_bytes())
            with patch.dict(os.environ,LOCALAPPDATA=str(self.folder)),patch.object(app,'baseline'),patch.object(app,'publish',side_effect=verify):
                app.migrate(alias)
            self.assertEqual(app.preferences.read(),Preferences(source/'preferences.json').read())
            self.assertTrue(all((state/name).exists() for name in names))

    def test_previous_desktop_user_folder_is_also_supported(self):
        source=self.folder/"old-user-data";state=source/"state";state.mkdir(parents=True)
        raw=b'{"source":{"sha256":"source"}}';(state/"account.json").write_bytes(raw)
        home=self.folder/"new-user-data";home.mkdir();app=desktop.Desktop(home,Path("unused.exe"));copies=[]
        def inspect(stage):copies.append((stage/"account.json").read_bytes())
        with patch.object(app,"baseline") as baseline,patch.object(app,"publish",side_effect=inspect):app.migrate(str(source))
        baseline.assert_called_once_with(source.resolve()/"baseline")
        self.assertEqual(copies,[raw]);self.assertEqual((state/"account.json").read_bytes(),raw)

if __name__=="__main__":unittest.main()

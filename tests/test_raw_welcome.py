"""Raw export first-run regression; synthetic input, no user data or real network."""
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import uuid
from local_app.desktop import Desktop
from local_app.data import ROOT


class RawWelcomeTests(unittest.TestCase):
    def setUp(self):
        self.folder=ROOT/'build/test/p5/raw-welcome-tests'/uuid.uuid4().hex
        self.folder.mkdir(parents=True)
        self.value=json.loads((ROOT/'build/test/research/growth-exporter/synthetic-exclusive-output.json').read_bytes())
        self.value['growth']['memberCards'][0].update(cardRank=2,awakeCount=1)
        self.home=self.folder/'new';self.home.mkdir()
        self.formal=self.folder/'local/org.ournotes.teamup'
        (self.formal/'state').mkdir(parents=True)
        (self.formal/'state/account.json').write_text('{"qa":"not auto loaded"}')
        self.env=patch.dict('os.environ',{'OURNOTES_EXPERIMENTAL':'1','LOCALAPPDATA':str(self.folder/'local')})
        self.env.start()
        self.desktop=Desktop(self.home,Path('unused.exe'))
    def tearDown(self):
        self.env.stop();shutil.rmtree(self.folder)
    def test_recognized_export_offers_explicit_copy_before_any_download_or_write(self):
        with patch.object(self.desktop,'baseline') as baseline:
            self.desktop.welcome_import({'text':json.dumps(self.value),'name':'raw.json'})
        state=self.desktop.state()
        self.assertEqual(state['phase'],'raw-update')
        self.assertEqual(state['rawImport']['counts'],{'members':1,'snaps':1})
        self.assertEqual(state['rawImport']['existingHome'],str(self.formal.resolve()))
        self.assertFalse(state['ready']);baseline.assert_not_called()
        self.assertFalse((self.home/'state').exists())
    def test_missing_real_saved_profile_never_selects_workspace_or_example(self):
        (self.formal/'state/account.json').unlink()
        self.desktop.welcome_import({'text':json.dumps(self.value)})
        self.assertIsNone(self.desktop.state()['rawImport']['existingHome'])
        with self.assertRaises(Exception):self.desktop.copy_for_raw({'id':self.desktop.raw_import['id'],'confirmCopy':True})
        self.assertFalse((self.home/'state').exists())
    def test_copy_requires_explicit_consent_then_hands_off_readonly_preview(self):
        self.desktop.welcome_import({'text':json.dumps(self.value)})
        pending=self.desktop.raw_import;before=(self.formal/'state/account.json').read_bytes()
        with patch.object(self.desktop,'migrate') as migrate:
            for request in ({'id':pending['id']},{'id':'stale','confirmCopy':True}):
                with self.assertRaises(Exception):self.desktop.copy_for_raw(request)
            migrate.assert_not_called()
        preview={'canCommit':False,'rawReview':{'records':[]}}
        fake=SimpleNamespace(update_files=lambda action,data:preview)
        def migrate(source):self.assertEqual(source,str(self.formal.resolve()));self.desktop.app=fake
        with patch.object(self.desktop,'migrate',side_effect=migrate):
            self.desktop.copy_for_raw({'id':pending['id'],'confirmCopy':True})
        self.assertIs(fake.welcome_preview,preview);self.assertIsNone(self.desktop.raw_import)
        self.assertEqual((self.formal/'state/account.json').read_bytes(),before)


if __name__=='__main__':unittest.main()

from pathlib import Path
import json
import shutil
import unittest
from unittest.mock import patch
import uuid
from adapters.otonote import InputError
from local_app.data import ROOT
from local_app.preferences import Preferences

class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.home=ROOT/'build/test/preferences-tests'/uuid.uuid4().hex;self.home.mkdir(parents=True)
        self.path=self.home/'preferences.json';self.store=Preferences(self.path)
    def tearDown(self):shutil.rmtree(self.home)
    def test_default_is_readonly_and_restart_preserves_both_modes(self):
        self.assertEqual(self.store.read()['theme'],'light');self.assertFalse(self.path.exists())
        selected={'mode':'challenge','musicId':100001,'scoreId':10000100,'goal':'score','boost':3,'challengeConsumption':200,'budgetMs':3000,'perfectRate':97.5,'missCount':1}
        self.store.save({'selection':selected});self.store.save({'theme':'dark'})
        restored=Preferences(self.path).read()
        self.assertEqual(restored['theme'],'dark');self.assertEqual(restored['selection'],selected)
    def test_free_comparison_overrides_survive_mode_switch(self):
        free=dict(mode='free',compareSongs=True,songBandId='all',minLevel=0,maxLevel=26,
                  scoreOverrides={str(10000000+i):'exclude' for i in range(450)})
        self.store.save({'selection':free})
        self.assertEqual(Preferences(self.path).read()['selection'],free)
        self.store.save({'selection':dict(mode='trial',compareSongs=True)})
        self.assertEqual(Preferences(self.path).read()['byMode']['free'],free)
        with self.assertRaises(InputError):
            self.store.save({'selection':dict(free,scoreOverrides={'1':'unknown'})})

    def test_legacy_selection_survives_switch_and_restart(self):
        free=dict(mode='free',perfectRate=90,missCount=2,compareSongs=False,goal='items')
        trial=dict(mode='trial',perfectRate=100,compareSongs=True,budgetMs=3000)
        old={'format':'ournotes-team-up.preferences/1','theme':'dark','selection':free}
        self.path.write_text(json.dumps(old),encoding='utf8')
        self.store.save({'selection':trial})
        self.store.save({'theme':'light'})
        restored=Preferences(self.path).read()
        self.assertEqual(restored['selection'],trial)
        self.assertEqual(restored['byMode'],dict(free=free,trial=trial))
        restored['byMode']['trial']['password']='invalid'
        restored.pop('notice')
        self.path.write_text(json.dumps(restored),encoding='utf8')
        self.assertTrue(self.store.read()['notice'])

    def test_credentials_results_and_invalid_values_are_not_saved(self):
        for payload in ({'password':'QA_NOT_A_SECRET'},{'selection':{'team':[1]}},{'selection':{'boost':True}},
                        {'selection':{'musicId':-1}},{'theme':'unknown'},{'selection':{'goal':'unknown'}},
                        {'selection':{'perfectRate':101}},{'selection':{'perfectRate':'97.5'}},{'selection':{'missCount':1.5}}):
            with self.assertRaises(InputError):self.store.save(payload)
        self.assertFalse(self.path.exists())
    def test_corruption_does_not_overwrite_file_or_expose_content(self):
        raw=b'{"password":"QA_PRIVATE_MARKER"}';self.path.write_bytes(raw)
        restored=self.store.read();self.assertEqual(restored['selection'],{});self.assertTrue(restored['notice'])
        self.assertNotIn('QA_PRIVATE_MARKER',json.dumps(restored));self.assertEqual(self.path.read_bytes(),raw)
    def test_failed_save_keeps_previous_preferences(self):
        self.store.save({'theme':'dark'});old=self.path.read_bytes()
        with patch('local_app.preferences.os.replace',side_effect=OSError('private detail')):
            with self.assertRaises(InputError):self.store.save({'theme':'light'})
        self.assertEqual(self.path.read_bytes(),old);self.assertEqual(list(self.home.glob('*.tmp')),[])
    def test_extended_arena_budgets_survive_restart(self):
        for budget in (300000,600000,0):
            self.store.save({'selection':{'mode':'arena','arenaAutoCompare':True,'arenaUnlimited':budget==0,'budgetMs':budget}})
            self.assertEqual(Preferences(self.path).read()['selection']['budgetMs'],budget)
        with self.assertRaises(InputError):self.store.save({'selection':{'budgetMs':600001}})

if __name__=='__main__':unittest.main()

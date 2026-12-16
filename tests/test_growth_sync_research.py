"""Research adapter rejection tests. Synthetic observations are never recommendations."""
import copy
import json
from pathlib import Path
import sys
import unittest
from local_app.data import Catalog,ROOT,P1
from adapters.otonote import InputError
from research.growth_sync_adapter import adapt,preview

PACKAGE=ROOT/'build/test/research/growth-exporter/windows-alpha3/ournotes-growth-windows-x64'


@unittest.skipUnless((PACKAGE/'tools/growth_levels.py').is_file(),'download and verify upstream research component first')
class GrowthSyncResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog=Catalog()
        sys.path.insert(0,str(PACKAGE))
        from tools.growth_levels import GrowthLevels
        cls.projector=GrowthLevels(P1/'master-source/hk-tw-mo')
        cls.fixture=json.loads((ROOT/'build/test/research/growth-exporter/synthetic-exclusive-output.json').read_bytes())
        cls.fixture['growth']['memberCards'][0].update(cardRank=2,awakeCount=1)
    def adapted(self,value=None,projector=True):
        return adapt(json.dumps(value or self.fixture).encode(),self.catalog,self.projector if projector else None)
    def rejected(self,value):
        with self.assertRaises(InputError):self.adapted(value)
    def test_member_awakening_and_training_are_distinct_and_snapshot_is_unbound(self):
        out=self.adapted();m=out['facts']['eligible']['members'][0]
        self.assertEqual((m['rank'],m['awake']),(2,1))
        self.assertFalse(out['calculationEligible']);self.assertNotIn('sourceReleaseId',out['source'])
        self.assertTrue(out['snapshot']['datasetId'].startswith('unbound:'))
    def test_credential_fields_are_rejected_not_preserved(self):
        for location in ('root','source','member'):
            x=copy.deepcopy(self.fixture)
            target=x if location=='root' else x['source'] if location=='source' else x['growth']['memberCards'][0]
            target['access_token']='OFFLINE_SENTINEL';self.rejected(x)
    def test_untrusted_derived_levels_are_not_used(self):
        x=copy.deepcopy(self.fixture);x['derived']={'growth':{'memberCards':[{'masterId':1,'level':999}]}}
        self.assertEqual(self.adapted(x)['facts']['eligible']['members'][0]['level'],1)
    def test_unobserved_and_observed_zero_tgw_remain_distinct(self):
        self.assertEqual(self.adapted()['facts']['player']['vipRank'],1)
        x=copy.deepcopy(self.fixture);x['coverage']['tgw']='not_observed';x['growth']['tgw']=None
        self.assertIsNone(self.adapted(x)['facts']['player']['vipRank'])
        self.assertIn('tgw-point-thresholds',self.adapted(projector=False)['blockers'])
    def test_bad_source_version_and_decoder_are_not_accepted(self):
        for field,value in [('schemaVersion',True),('decoderProfile','unknown'),('complete',True)]:
            x=copy.deepcopy(self.fixture);x[field]=value;self.rejected(x)
        for field,value in [('region','JP'),('serverId','global-en'),('clientVersion','unknown')]:
            x=copy.deepcopy(self.fixture);x['source'][field]=value;self.rejected(x)
    def test_duplicate_unknown_card_or_invalid_stage_is_not_filled(self):
        for change in ('duplicate','unknown','stage-zero','boolean'):
            x=copy.deepcopy(self.fixture);row=x['growth']['memberCards'][0]
            if change=='duplicate':x['growth']['memberCards'].append(copy.deepcopy(row))
            elif change=='unknown':row['masterId']=999999
            elif change=='stage-zero':row['awakeCount']=0
            else:row['cardRank']=True
            self.rejected(x)
    def test_coverage_inconsistency_is_rejected(self):
        x=copy.deepcopy(self.fixture);x['coverage']['memberCards']='not_observed';self.rejected(x)
        x=copy.deepcopy(self.fixture);x['growth']['memberCards']=None;self.rejected(x)
    def test_preview_cannot_become_a_bound_calculation_report(self):
        old=json.loads((P1/'local/personal-growth.bound.json').read_bytes());before=copy.deepcopy(old)
        out,view=preview(old,self.adapted(),self.catalog)
        self.assertFalse(view['canConfirm']);self.assertFalse(out['calculationEligible'])
        self.assertNotEqual(out['snapshot']['format'],'ournotes.owned-snapshot/1')
        self.assertTrue(out['snapshot']['datasetId'].startswith('unbound:'))
        self.assertEqual(out['counts'],old['counts']);self.assertEqual(old,before)
    def test_duplicate_json_keys_and_nonfinite_values_rejected(self):
        for raw in (b'{"format":1,"format":2}',b'{"x":NaN}'):
            with self.assertRaises(InputError):adapt(raw,self.catalog,self.projector)


if __name__=='__main__':unittest.main()

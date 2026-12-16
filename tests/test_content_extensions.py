"""Reviewed content may grow; new mechanics and modified old rows may not."""
import copy,json,unittest
from local_app.data import ROOT,Catalog
from local_app.compatibility import validate_dataset,REVIEWED_RULES

class ContentExtensionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=json.loads((ROOT/'build/test/p8-arena-auto/generated/deck-data.json').read_bytes())
        cls.base=json.loads((ROOT/'build/baseline/public/deck-data.json').read_bytes())
    def test_new_activity_and_cards_are_accepted_with_independent_source_checks(self):
        c=Catalog(ROOT/'build/test/p8-arena-auto/generated');self.assertEqual(len(c.cards['members']),78)
        self.assertEqual(len(c.cards['snaps']),80);self.assertEqual(len(c.songs),95)
        self.assertTrue(next(e for e in c.events if e['id']==5)['challengeSupported'])
        p=c.data['provenance'];self.assertNotEqual(p['catalog']['resourceVersion'],p['publicProjection']['decodedMasterResourceVersion'])
        self.assertEqual(c.manifest['masterVersion'],p['master']['version'])
    def test_future_known_shape_accepts_new_data_only(self):
        d=copy.deepcopy(self.data);t=d['master']['MasterLeaderSkillEffect'];row=t['rows'][-1].copy()
        row[t['columns'].index('_id')]=1000001;row[t['columns'].index('_leaderSkillID')]=100001;row[t['columns'].index('_effectValue')]=1234;t['rows'].append(row)
        validate_dataset(d,self.base)
    def test_modified_old_row_new_mechanic_missing_row_and_invalid_values_rejected(self):
        for kind in ('modified','mechanic','deleted','badtype','negative'):
            d=copy.deepcopy(self.data);t=d['master']['MasterLeaderSkillEffect']
            if kind=='modified':t['rows'][0][t['columns'].index('_effectValue')]+=1
            elif kind=='deleted':t['rows'].pop()
            else:
                row=t['rows'][-1].copy();row[t['columns'].index('_id')]=1000001;t['rows'].append(row)
                row[t['columns'].index('_skillEffectType' if kind=='mechanic' else '_effectValue')]=999999 if kind=='mechanic' else True if kind=='badtype' else -1
            with self.subTest(kind=kind),self.assertRaises(ValueError):validate_dataset(d,self.base)
    def test_new_reward_group_requires_validated_table_content(self):
        d=copy.deepcopy(self.data);t=d['master']['MasterLiveEventReward'];t['rows'][-1][t['columns'].index('_resourceType')]=999999
        with self.assertRaises(ValueError):validate_dataset(d,self.base)

if __name__=='__main__':unittest.main()

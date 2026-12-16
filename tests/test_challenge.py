"""Challenge adapter boundaries use the reviewed real Master; mutations test rejection only."""
import copy
import unittest
import shutil
import uuid
from local_app.data import Catalog, ROOT
from local_app.resource import ComputeLease
from local_app.server import Application


class ChallengeBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=Catalog()

    def parameters(self):
        c=self.catalog;e=next(e for e in c.events if e['challengeSupported'])
        pair=e['challengeSongs'][0];song=next(s for s in c.songs if s['id']==pair['musicId'])
        return dict(goal='pt',mode='challenge',eventId=e['id'],**pair,scoreId=song['difficulties'][0]['scoreId'],
                    challengeConsumption=min(c.challenge_counts),budgetMs=3000)

    def test_challenge_options_and_song_ids_are_master_derived(self):
        c=self.catalog
        self.assertEqual(c.challenge_counts,{200,400,800,1600}) # observed reviewed Master, not application defaults
        for e in c.events:
            self.assertTrue(e['challengeSupported'],e['challengeReason'])
            expected=[dict(challengeMusicId=r['_id'],musicId=r['_liveMusicId']) for r in c.tables['MasterChallengeMusic'] if r['_eventId']==e['id']]
            self.assertEqual(e['challengeSongs'],expected)
        for goal in ('pt','score'):
            p=dict(self.parameters(),goal=goal);self.assertEqual(c.normalize(p),dict(p,resultLimit=3))

    def test_modes_cannot_share_consumption_or_optimize_currency_earnings(self):
        p=self.parameters()
        for changes in [dict(mode='unknown'),dict(goal='power'),dict(boost=0),dict(challengeMusicId=999),
                        dict(challengeMusicId=True),dict(challengeConsumption=0),dict(challengeConsumption=201),
                        dict(challengeConsumption=True),dict(challengeConsumption='200'),dict(eventId=3)]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.catalog.normalize(dict(p,**changes))
        for key in ('challengeMusicId','challengeConsumption'):
            bad=dict(p);bad.pop(key)
            with self.assertRaises(ValueError):self.catalog.normalize(bad)
        p['mode']='free'
        with self.assertRaises(ValueError):self.catalog.normalize(p)

    def test_unsupported_or_incomplete_challenge_does_not_fallback(self):
        c=copy.copy(self.catalog);c.events=copy.deepcopy(c.events);p=self.parameters()
        e=next(e for e in c.events if e['id']==p['eventId']);e['challengeSupported']=False;e['challengeReason']='挑战歌曲资料缺失'
        with self.assertRaisesRegex(ValueError,'挑战歌曲资料缺失'):c.normalize(p)
        free=dict(goal='power',musicId=p['musicId'],scoreId=p['scoreId'],eventId=p['eventId'],budgetMs=3000)
        self.assertEqual(c.normalize(free)['mode'],'free')

    def test_native_options_must_match_same_master(self):
        c=copy.copy(self.catalog)
        with self.assertRaisesRegex(ValueError,'不一致'):c.accept_native_options({'boostOptions':[],'challengeOptions':[{'count':201}]})


@unittest.skipUnless((ROOT/'target/release/ON-Team.exe').exists(),'build worker first')
class ChallengeNativeGuardTests(unittest.TestCase):
    def test_worker_rejects_cross_event_or_consumption_even_without_api_normalization(self):
        directory=ROOT/'build/test/p4/challenge'/uuid.uuid4().hex
        with ComputeLease():
            app=Application(directory)
            try:
                e=app.catalog.events[0];pair=e['challengeSongs'][0]
                song=next(s for s in app.catalog.songs if s['id']==pair['musicId'])
                p=dict(mode='challenge',goal='pt',**pair,scoreId=song['difficulties'][0]['scoreId'],
                       eventId=e['id'],challengeConsumption=min(app.catalog.challenge_counts),budgetMs=3000)
                for changes in (dict(mode=False),dict(eventId=app.catalog.events[-1]['id']),dict(challengeConsumption=0),
                                dict(boost=0),dict(goal='power'),dict(musicId=app.catalog.songs[0]['id'])):
                    messages=[]
                    with self.assertRaises(RuntimeError):app.execute(app.report,dict(p,**changes),messages.append,wall=10)
                    self.assertTrue(any(m['type']=='error' for m in messages),(changes,messages))
                    self.assertFalse(any(m['type']=='result' for m in messages))
            finally:app.close();shutil.rmtree(directory)


if __name__=='__main__':unittest.main()

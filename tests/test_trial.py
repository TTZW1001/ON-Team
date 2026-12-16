"""Trial songs have independent score maxima, not Challenge PT costs."""
import copy
import unittest
from fractions import Fraction
from local_app.data import Catalog
from local_app.song_comparison import score_bounds
from adapters.otonote import InputError

class TrialTests(unittest.TestCase):
    def setUp(self):
        self.catalog=object.__new__(Catalog)
        self.catalog.events=[dict(id=8,supported=True,trialSupported=True,
            challengeSupported=False,challengeReason='not challenge',
            trialSongs=[dict(trialMusicId=i,musicId=100+i) for i in (1,2,3)])]
        self.catalog.songs=[dict(id=100+i,difficulties=[dict(name='EXPERT',scoreId=1000+i)]) for i in (1,2,3)]
        self.catalog.boost_counts={0,1,2};self.catalog.challenge_counts={200}
        self.request=dict(mode='trial',goal='score',eventId=8,musicId=101,scoreId=1001,trialMusicId=1,boost=1,budgetMs=3000)

    def test_trial_consumes_boost(self):
        self.assertEqual(self.catalog.normalize(self.request)['boost'],1)
        for extra in [dict(challengeConsumption=200),dict(goal='pt'),dict(missCount=1),dict(trialMusicId=2),dict(boost=999)]:
            with self.subTest(extra=extra),self.assertRaises(InputError):
                self.catalog.normalize({**self.request,**extra})

    def test_trial_not_accepted_as_free_or_challenge(self):
        for mode in ('free','challenge'):
            with self.assertRaises(InputError):self.catalog.normalize({**self.request,'mode':mode})

    def test_all_trial_songs_receive_their_own_ids(self):
        value=self.catalog.normalize({**self.request,'compareSongs':True,'difficulty':'EXPERT'})
        self.assertEqual([p['trialMusicId'] for p in value['candidateSongs']],[1,2,3])
        self.assertTrue(all(p['mode']=='trial' and 'challengeConsumption' not in p for p in value['candidateSongs']))

    def test_maximum_is_not_compared_as_mean(self):
        team=dict(maxScoreExact=dict(numerator='200',denominator='1'),meanScoreExact=dict(numerator='100',denominator='1'))
        self.assertEqual(score_bounds(team,'score'),(Fraction(200),Fraction(200)))

if __name__=='__main__':unittest.main()

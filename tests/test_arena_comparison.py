"""Synthetic score certificates test comparison, not any game formula."""
import copy,unittest
from local_app.arena_comparison import finish

def team(identity,score=None,interval=None):
    wire=lambda n:{'numerator':str(n),'denominator':'1'}
    return {'members':[identity]*5,'snaps':[1,2,3,4,5],'leaderId':identity,'power':100,'meanScore':score,
        'meanScoreExact':wire(score) if score is not None else None,
        'scoreIntervalExact':{'lower':wire(interval[0]),'upper':wire(interval[1])} if interval else None}

def result(cases,total=None):
    return {'teams':copy.deepcopy(cases[0]['teams']),'rankComparisons':cases,'arenaComparison':{'total':total or len(cases)},'search':{}}

class ComparisonTests(unittest.TestCase):
    def test_robust_and_ceiling_are_separate_without_assuming_probability(self):
        r=finish(result([{'ranks':[1,1,1],'teams':[team(1,500),team(2,200)]},{'ranks':[5,5,5],'teams':[team(1,10),team(2,100)]}]))
        self.assertEqual([t['leaderId'] for t in r['teams']],[2,1]);self.assertEqual(r['teams'][0]['arenaSummary']['kind'],'robust')
        self.assertEqual(r['teams'][1]['arenaSummary']['kind'],'ceiling');self.assertFalse(r['arenaComparison']['commonWinner'])
        self.assertEqual(r['search']['optimality'],'unproven');self.assertIsNone(r['teams'][0]['meanScore'])
    def test_partial_coverage_is_never_a_complete_lower_bound_or_global_proof(self):
        r=finish(result([{'ranks':[5,5,5],'teams':[team(1,100),team(2,90)]}],125))
        self.assertFalse(r['arenaComparison']['complete']);self.assertFalse(r['arenaComparison']['rankingCertified'])
        self.assertFalse(r['teams'][0]['arenaSummary']['complete']);self.assertIn('部分',r['arenaComparison']['message'])
    def test_overlapping_luck_intervals_do_not_certify_ranking(self):
        r=finish(result([{'ranks':[1,3,5],'teams':[team(1,interval=(100,200)),team(2,interval=(90,210))]}]))
        self.assertFalse(r['arenaComparison']['rankingCertified']);self.assertFalse(r['arenaComparison']['commonWinner'])
    def test_complete_common_winner_is_only_within_generated_candidates(self):
        r=finish(result([{'ranks':[1,1,1],'teams':[team(1,500),team(2,200)]},{'ranks':[5,5,5],'teams':[team(1,100),team(2,90)]}]))
        self.assertTrue(r['arenaComparison']['commonWinner']);self.assertEqual(r['search']['optimality'],'unproven')
    def test_no_completed_case_is_only_quick_candidate(self):
        raw=result([{'ranks':[1,1,1],'teams':[team(1,500)]}],125);raw['rankComparisons']=[]
        r=finish(raw);self.assertEqual(r['teams'][0]['arenaSummary']['kind'],'quick');self.assertFalse(r['arenaComparison']['complete'])
    def test_original_core_bound_plus_all_cases_can_certify_robust_optimum(self):
        raw=result([{'ranks':[1,1,1],'teams':[team(1,500),team(2,200)]},{'ranks':[5,5,5],'teams':[team(1,100),team(2,90)]}])
        raw['arenaComparison']['proof']={'ranks':[5,5,5],'completion':'Complete','optimality':'proven','team':team(1,100)}
        self.assertEqual(finish(raw)['search']['optimality'],'proven')
        for change in ('timeout','notWorst','partial'):
            test=copy.deepcopy(raw)
            if change=='timeout':test['arenaComparison']['proof']['completion']='TimedOut'
            elif change=='notWorst':test['rankComparisons'][0]['teams'][0]=team(1,80)
            else:test['arenaComparison']['total']=125
            self.assertEqual(finish(test)['search']['optimality'],'unproven')
    def test_timed_out_proof_retains_candidates_without_claiming_optimum(self):
        raw=result([{'ranks':[5,5,5],'teams':[team(1,100),team(2,90)]}])
        raw['arenaComparison']['proof']={'ranks':[5,5,5],'completion':'TimedOut','optimality':'unproven','team':team(3,110)}
        checked=finish(raw)
        self.assertEqual(checked['search']['optimality'],'unproven')
        self.assertEqual(len(checked['teams']),2)
        self.assertIn('最优搜索未完成',checked['arenaComparison']['message'])

if __name__=='__main__':unittest.main()

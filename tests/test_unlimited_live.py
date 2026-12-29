"""Unlimited live budgets and parallel all-song scheduling boundaries."""
import json,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from adapters.otonote import InputError
from local_app.arena import view as arena_view
from local_app.data import Catalog
from local_app.song_comparison import run

ROOT=Path(__file__).resolve().parents[1]
class UnlimitedLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog=Catalog(ROOT/'build/test/p29-trial/generated')
    def test_normalize_free_challenge_and_all_challenge_songs(self):
        c=self.catalog;event=next(e for e in c.events if e['id']==5);pair=event['challengeSongs'][0]
        song=next(s for s in c.songs if s['id']==pair['musicId']);score=next(d['scoreId'] for d in song['difficulties'] if d['name']=='EXPERT')
        base=dict(mode='free',goal='pt',eventId=5,musicId=song['id'],scoreId=score,boost=0)
        challenge={k:v for k,v in base.items() if k!='boost'}
        challenge.update(mode='challenge',challengeMusicId=pair['challengeMusicId'],challengeConsumption=min(c.challenge_counts))
        for value in (base,challenge,dict(challenge,compareSongs=True,difficulty='EXPERT')):
            for budget in (0,300000,600000):
                with self.subTest(mode=value['mode'],compare=value.get('compareSongs'),budget=budget):
                    normalized=c.normalize(dict(value,budgetMs=budget,perfectRate=97.5,missCount=1))
                    self.assertEqual(normalized['budgetMs'],budget)
                    self.assertEqual(normalized['perfectRate'],97.5)
                    self.assertEqual(normalized['missCount'],1)
                    self.assertTrue(all(p['budgetMs']==budget and p['perfectRate']==97.5 and p['missCount']==1 for p in normalized.get('candidateSongs',[])))
            for budget in (-1,True,600001):
                with self.assertRaises(InputError):c.normalize(dict(value,budgetMs=budget))
        self.assertEqual(c.normalize(dict(base,budgetMs=3000,perfectRate=100,missCount=0)), c.normalize(dict(base,budgetMs=3000)))
        for misses in (None, True, '1', -1, 1.25):
            with self.assertRaisesRegex(InputError,'Miss'):
                c.normalize(dict(base,budgetMs=3000,missCount=misses))
        for rate in (None, True, '97.5', -1, 100.01, float('nan')):
            with self.assertRaisesRegex(InputError,'Perfect'):
                c.normalize(dict(base,budgetMs=3000,perfectRate=rate))

    def test_free_comparison_filters_songs_and_validates_display_limit(self):
        c = self.catalog
        band = next(b for b in c.bands if sum(b['id'] in s['bandIds'] for s in c.songs) > 10)
        value = dict(mode='free', goal='score', eventId=5, boost=0, compareSongs=True,
                     difficulty='EXPERT', songBandId=band['id'], budgetMs=30000, resultLimit=10, perfectRate=97)
        result = c.normalize(value)
        expected = {s['id'] for s in c.songs if band['id'] in s['bandIds'] and any(d['name']=='EXPERT' for d in s['difficulties'])}
        self.assertEqual({p['musicId'] for p in result['candidateSongs']}, expected)
        self.assertEqual(result['resultLimit'], 10)
        self.assertTrue(all(p['perfectRate']==97 for p in result['candidateSongs']))
        for invalid in (dict(songBandId=987654), dict(resultLimit=11), dict(goal='power')):
            with self.assertRaises(InputError):
                c.normalize({**value, **invalid})

    def test_arena_uses_only_the_current_leagues_public_charts(self):
        c = self.catalog
        rotation = c.metadata['arena']['intl']['regulations'][0]
        clock = SimpleNamespace(now=lambda: (rotation['startAt']+rotation['endAt'])//2, uncertainty=0)
        arena = arena_view(c, clock)
        league = next(l for l in arena['leagues'] if l['current'] and l['scoreIds'])
        value = dict(mode='arena', goal='score', arenaLeagueId=league['id'],
                     arenaRegulationId=league['current']['id'], compareSongs=True, difficulty='EXPERT',
                     arenaAutoCompare=True, arenaUnlimited=True, budgetMs=0)
        normalized = c.normalize(value, clock)
        expected = {d['scoreId'] for s in c.songs if s['id'] in league['songIds']
                    for d in s['difficulties'] if d['name']=='EXPERT' and d['scoreId'] in league['scoreIds']}
        self.assertEqual({p['scoreId'] for p in normalized['candidateSongs']}, expected)
        self.assertIn(normalized['screenRank'], arena['rankOptions'])
        manual = c.normalize({**value, 'arenaAutoCompare':False, 'arenaUnlimited':False, 'arenaRank':3}, clock)
        self.assertEqual(manual['budgetMs'],0)
        self.assertNotIn('screenRank',manual)
        with self.assertRaises(InputError):
            c.normalize(value, SimpleNamespace(now=lambda: None, uncertainty=0))


class SongScheduleTests(unittest.TestCase):
    def schedule(self, mode, responder, *, count=2, budget=0, extra=None, threads=None):
        requests, messages = [], []
        job = {'_cancel':threading.Event(), 'notices':[]}
        songs = [dict(mode=mode, musicId=i, scoreId=i, arenaAutoCompare=bool((extra or {}).get("arenaAutoCompare"))) for i in range(1,count+1)]

        def execute(report, request, receive, **kwargs):
            requests.append(request['songBatch'])
            for index, row in enumerate(request['songBatch']):
                receive({'type':'songBegin','index':index})
                responder(row, receive, job)
                if job['_cancel'].is_set():
                    return {'reason':'cancelled'}
                if kwargs.get('decided') and kwargs['decided'].is_set():
                    return {'reason':'boundReached'}
                receive({'type':'songEnd','index':index})
            return {'reason':'exited'}

        app = SimpleNamespace(closing=False, lock=threading.RLock(), execute=execute)
        if threads:
            app.compute_worker = SimpleNamespace(threads=threads)
        params = dict(mode=mode, candidateSongs=songs, omittedSongs=[], budgetMs=budget,
                      goal='score', difficulty='EXPERT', **(extra or {}))
        metrics = run(app, job, {}, params, messages.append)
        return requests, messages, metrics

    @staticmethod
    def score_result(row, proven=False):
        score={'numerator':str(row['musicId']),'denominator':'1'}
        return {'type':'result','teams':[{'meanScoreExact':score,'members':[1], 'snaps':[2]}],
                'search':{'optimality':'proven' if proven else 'unproven','completion':'Complete'}}

    def test_unlimited_gives_every_song_a_finite_turn_before_unlimited_search(self):
        for mode in ('free','challenge'):
            with self.subTest(mode=mode):
                requests,messages,metrics=self.schedule(mode,
                    lambda row,send,job:send(self.score_result(row, proven=row['budgetMs']==0)), count=12,
                    extra={'resultLimit':10})
                self.assertTrue(all(r['screenSongs'] for r in requests[0]))
                self.assertEqual([[r['budgetMs'] for r in phase] for phase in requests[:3]],
                                 [[800]*12,[1500]*12,[8000]*12])
                self.assertEqual([[r['budgetMs'] for r in phase] for phase in requests[3:]],[[0]]*12)
                self.assertTrue(all(r.get('incumbent') for phase in requests[1:] for r in phase))
                self.assertEqual([t['musicId'] for t in messages[0]['teams']],list(range(12,2,-1)))
                self.assertEqual(messages[0]['search']['optimality'],'proven')
                self.assertEqual(metrics['screenedSongs'],12)

    def test_parallel_bound_does_not_drop_queued_winner(self):
        def respond(row, send, job):
            if row['budgetMs']:
                send(self.score_result(row))
            elif row['musicId'] == 3:
                send({'type':'progress','search':{'objectiveUpperExact':{'numerator':'3','denominator':'1'}}})
            else:
                result = self.score_result(row, proven=True)
                result['teams'][0]['meanScoreExact']['numerator'] = str(7 + row['musicId'])
                send(result)
        requests, messages, _ = self.schedule('free', respond, count=3, threads=2)
        self.assertEqual([[r['musicId'] for r in wave] for wave in requests[3:]], [[3, 2], [1]])
        self.assertEqual(messages[0]['teams'][0]['musicId'], 2)
        self.assertEqual(messages[0]['search']['optimality'], 'proven')

    def test_global_bounds_skip_a_loser_and_end_its_deep_search(self):
        def wire(numerator,denominator=1):
            return {'numerator':str(numerator),'denominator':str(denominator)}

        def respond(row, send, job):
            music_id=row['musicId']
            if music_id==2 and row['budgetMs']==0:
                # A proper whole-domain bound, even though the engine hasn't
                # established the exact best team for this particular song.
                send({'type':'progress','search':{'objectiveUpperExact':wire(299,100)}})
                return
            result=self.score_result(row,proven=music_id==3 and row['budgetMs']==1500)
            if music_id==1:
                result['search']['objectiveUpperExact']=wire(29,10)
            send(result)

        requests,messages,metrics=self.schedule('challenge',respond,count=3)
        self.assertEqual([[r['musicId'] for r in phase] for phase in requests],[[1,2,3],[3,2],[2],[2]])
        result=messages[0]
        self.assertEqual(result['search']['exitReason'],'winnerProven')
        self.assertEqual(result['teams'][0]['musicId'],3)
        others=[r for r in result['songComparisons'] if r['musicId']!=3]
        self.assertTrue(all(r['cannotBeatWinner'] and r['search']['optimality']=='unproven' for r in others))
        self.assertEqual(metrics['reason'],'exited')

    def test_unlimited_retries_a_song_without_an_initial_candidate(self):
        def respond(row, send, job):
            if row['musicId']==2 and row.get('screenSongs'):
                send({'type':'error','message':'initial budget exhausted'})
            else:
                send(self.score_result(row,proven=not row.get('screenSongs')))
        requests,messages,_=self.schedule('free',respond)
        self.assertEqual([r['musicId'] for r in requests[1]],[2,1])
        self.assertNotIn('incumbent',requests[1][0])
        self.assertEqual(messages[0]['comparedCount'],2)
        self.assertEqual(messages[0]['teams'][0]['musicId'],2)
        self.assertEqual(messages[0]['search']['optimality'],'proven')

    def test_unlimited_can_recover_when_every_finite_pass_has_no_results(self):
        def respond(row,send,job):
            if row['budgetMs']==0:send(self.score_result(row,proven=True))
        requests,messages,_=self.schedule('challenge',respond)
        self.assertEqual([r['musicId'] for phase in requests[3:] for r in phase],[1,2])
        self.assertEqual(messages[0]['comparedCount'],2)
        self.assertEqual(messages[0]['search']['optimality'],'proven')

    def test_finite_refinement_is_not_limited_to_the_first_five_songs(self):
        def respond(row,send,job):
            result=self.score_result(row,proven=not row.get('screenSongs'))
            # The weakest screening candidate becomes the strongest after refinement.
            if row['musicId']==1 and not row.get('screenSongs'):
                result['teams'][0]['meanScoreExact']['numerator']='99'
            send(result)
        requests,messages,_=self.schedule('free',respond,count=8,budget=60000)
        self.assertEqual(len(requests[1]),8)
        self.assertEqual(messages[0]['teams'][0]['musicId'],1)

    def test_a_proven_song_does_not_win_while_a_rival_can_exceed_it(self):
        def respond(row, send, job):
            result=self.score_result(row,proven=row['musicId']==2)
            if row['musicId']==1:
                result['search']['objectiveUpperExact']={'numerator':'201','denominator':'100'}
            send(result)

        _,messages,_=self.schedule('challenge',respond,budget=10000)
        self.assertEqual(messages[0]['search']['optimality'],'unproven')
        self.assertFalse(any(r.get('cannotBeatWinner') for r in messages[0]['songComparisons']))

    def test_stop_can_keep_completed_candidates_or_discard_them(self):
        def responder(keep):
            def answer(row, send, job):
                if row['musicId']==2:
                    job['_keepResults']=keep
                    job['_cancel'].set()
                else:
                    send(self.score_result(row))
            return answer
        requests,messages,metrics=self.schedule('free',responder(True))
        self.assertEqual(len(requests),1)
        self.assertEqual(metrics['reason'],'exited')
        self.assertEqual(messages[0]['search']['exitReason'],'stoppedWithResults')
        self.assertEqual(messages[0]['search']['optimality'],'unproven')
        self.assertEqual(messages[0]['comparedCount'],1)
        _,messages,metrics=self.schedule('free',responder(False))
        self.assertEqual(metrics['reason'],'cancelled')
        self.assertEqual(messages,[])

    def test_arena_does_not_rank_a_single_rank_estimate_against_all_ranks(self):
        from test_arena_comparison import team as native_team
        def respond(row, send, job):
            music_id=row['musicId']
            if not row['arenaAutoCompare']:
                self.assertEqual(row['arenaRank'],3)
                send({'type':'result','teams':[native_team(music_id,music_id*100)],
                      'search':{'optimality':'unproven','completion':'Complete'}})
            elif music_id==2:
                send({'type':'result','teams':[native_team(2)],'rankComparisons':[{'ranks':[5,5,5],'teams':[native_team(2,50)]}],
                      'arenaComparison':{'total':1},'search':{'optimality':'unproven','completion':'Complete'}})
        requests,messages,_=self.schedule('arena',respond,extra={'arenaAutoCompare':True,'arenaContext':{},'screenRank':3})
        self.assertEqual([[r['musicId'] for r in phase] for phase in requests],[[1,2],[2,1],[2,1]])
        result=messages[0]
        self.assertEqual([t['musicId'] for t in result['teams']],[2])
        self.assertEqual(result['rankCheckedCount'],1)
        self.assertEqual(result['search']['optimality'],'unproven')
        self.assertEqual({r['musicId']:r['comparisonKind'] for r in result['songComparisons']},{1:'rank',2:'allRanks'})

if __name__=='__main__':unittest.main()

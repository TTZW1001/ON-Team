"""Daily UX orchestration against reviewed public data. No authentication."""
import copy,json,shutil,threading,time,unittest,uuid
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
from local_app.data import ROOT
from local_app.server import Application
from local_app.updates import Updater,CLIENT,SourcesPending
from local_app.resource import ComputeLease
from local_app.song_comparison import run,score_bounds
from local_app.arena import view
from test_arena import transport

OUT=ROOT/'build/test/p6-daily';EXE=ROOT/'release/ON-Team/ON-Team.exe'

class DailyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.home=OUT/'tests'/uuid.uuid4().hex
        self.app=Application(self.home,binary=EXE,worker_args=['--compute'],worker_session=True)
        self.app.updater=Updater(self.app,self.app.store,transport);self.app.updater.run()
        self.assertEqual(self.app.updater.state()['phase'],'updated')
        self.event=max((e for e in self.app.catalog.events if e['challengeSupported']),key=lambda e:len(e['challengeSongs']))
        self.params=dict(mode='challenge',compareSongs=True,difficulty='EXPERT',goal='pt',eventId=self.event['id'],challengeConsumption=self.app.catalog.challenge_options[0]['count'],budgetMs=3000)
    def tearDown(self):
        self.app.close();self.app.media.thread.join(2)
        self.home.resolve().relative_to((OUT/'tests').resolve());shutil.rmtree(self.home)
    def wait(self,job):
        until=time.monotonic()+50
        while self.app.job['status']=='running' and time.monotonic()<until:time.sleep(.05)
        self.assertNotEqual(self.app.job['status'],'running');return self.app.state()['job']
    def test_comparison_uses_all_real_songs_and_exact_objective_order_for_both_goals(self):
        for goal in ('pt','score'):
            with self.subTest(goal=goal):
                request={**self.params,'goal':goal};job=self.wait(self.app.start(request))
                self.assertEqual(job['status'],'completed',job.get('error'))
                result=job['result'];rows=result['songComparisons']
                expected={s['challengeMusicId'] for s in self.event['challengeSongs']}
                self.assertEqual({r['challengeMusicId'] for r in rows},expected)
                self.assertTrue(all(r['status']=='completed' for r in rows),rows)
                winners=[r['bestTeam'] for r in rows]
                self.assertEqual(score_bounds(result['teams'][0],goal),max(score_bounds(t,goal) for t in winners))
                all_proven=all(r['search']['completion']=='Complete' and r['search']['optimality']=='proven' for r in rows)
                self.assertEqual(result['search']['optimality']=='proven',all_proven)
                self.assertTrue(self.app.start(request)['cacheHit'])
    def test_compare_conditions_are_derived_and_invalid_modes_or_options_rejected(self):
        normalized=self.app.catalog.normalize(self.params,self.app.updater.clock)
        self.assertGreater(len(normalized['candidateSongs']),1)
        for p in normalized['candidateSongs']:
            song=next(s for s in self.app.catalog.songs if s['id']==p['musicId'])
            self.assertEqual(next(d['name'] for d in song['difficulties'] if d['scoreId']==p['scoreId']),'EXPERT')
        for patch in ({'mode':'free'},{'goal':'power'},{'difficulty':'invented'},{'boost':0},{'candidateSongs':[]},{'compareSongs':1}):
            with self.subTest(patch=patch),self.assertRaises(ValueError):self.app.catalog.normalize({**self.params,**patch},self.app.updater.clock)
    def test_comparison_cancel_preserves_library_and_never_caches_partial(self):
        before=self.app.report_path.read_bytes();job=self.app.start({**self.params,'budgetMs':30000})
        time.sleep(.2);self.app.cancel(job['id']);job=self.wait(job)
        self.assertEqual(job['status'],'cancelled');self.assertIsNone(job['result'])
        self.assertEqual(self.app.report_path.read_bytes(),before);self.assertEqual(list((self.home/'cache').glob('*.json')),[])
    def test_arena_skill_preference_filters_same_character_only_and_keeps_valid_five(self):
        c=self.app.catalog;arena=view(c,self.app.updater.clock)
        league=next(l for l in arena['leagues'] if l['bandId']==1 and l['current'])
        song=next(s for s in c.songs if s['id'] in league['songIds'])
        score=next(d['scoreId'] for d in song['difficulties'] if d['name']=='EXPERT' and d['scoreId'] in league['scoreIds'])
        p=dict(mode='arena',goal='score',musicId=song['id'],scoreId=score,arenaLeagueId=league['id'],arenaRegulationId=league['current']['id'],arenaRank=3,arenaSkillPreference=1,budgetMs=3000)
        job=self.wait(self.app.start(p));self.assertEqual(job['status'],'completed',job.get('error'))
        preferred=set()
        for r in self.app.report['snapshot']['eligible']['members']:
            card=c.metadata['members'][str(r['id'])]
            if card['bandId']==1 and c.cards['members'][str(r['id'])]['gekisouSkills'][0]['mission']==1:preferred.add(card['characterId'])
        self.assertTrue(preferred)
        for t in job['result']['teams']:
            self.assertEqual(len({c.metadata['members'][str(i)]['characterId'] for i in t['members']}),5)
            for i in t['members']:
                if c.metadata['members'][str(i)]['characterId'] in preferred:self.assertEqual(c.cards['members'][str(i)]['gekisouSkills'][0]['mission'],1)
        self.assertTrue(any('限定' in n for n in job['notices']))
        with self.assertRaises(ValueError):c.normalize({**p,'arenaSkillPreference':True},self.app.updater.clock)
    def test_sources_pending_tries_public_projection_then_preserves_active_files(self):
        calls=[]
        def newer(address,maximum):
            calls.append(address);raw,h,t=transport(address,maximum)
            if address==CLIENT:
                d=json.loads(raw);d['master']['systemVersion']='QA_NEWER_MASTER';raw=json.dumps(d).encode()
            return raw,h,t
        before={p:p.read_bytes() for p in (self.app.report_path,self.app.store.root/'active.json')}
        u=Updater(self.app,self.app.store,newer)
        with patch.object(u,'public_candidate',side_effect=SourcesPending('公开原始资料尚未同步')) as rebuild:
            u.run();rebuild.assert_called_once()
        self.assertEqual(u.state()['updateKind'],'sources-pending');self.assertEqual(u.state()['retryAfterSeconds'],300)
        self.assertIsNotNone(u.next_check);self.assertFalse(any('/team-builder/' in a for a in calls))
        self.assertEqual({p:p.read_bytes() for p in before},before)
        u.transport=transport;u.run();self.assertEqual(u.state()['phase'],'current');self.assertIsNone(u.state()['updateKind'])

class IncompleteComparisonTests(unittest.TestCase):
    def test_one_unfinished_song_never_becomes_all_song_proof(self):
        value={'numerator':'100','denominator':'1'}
        first={'type':'result','teams':[{'estimatedPtExact':value,'meanScoreExact':value}],
            'search':{'optimality':'proven','completion':'Complete','visited':1,'nodes':1}}
        calls=[];messages=[]
        def execute(report,request,receive,**kwargs):
            calls.append(request)
            if len(calls)==1:
                for index in range(2):
                    receive({'type':'songBegin','index':index})
                    if index==0:receive(first)
                    receive({'type':'songEnd','index':index})
                return {'reason':'exited'}
            return {'reason':'wallLimit'}
        app=SimpleNamespace(closing=False,lock=threading.RLock(),execute=execute)
        job={'_cancel':threading.Event(),'notices':[]}
        songs=[dict(musicId=i,scoreId=i,challengeMusicId=i) for i in (1,2)]
        result=run(app,job,{},dict(candidateSongs=songs,omittedSongs=[],budgetMs=3000,mode='challenge',goal='pt',eventId=1,difficulty='EXPERT'),messages.append)
        self.assertEqual(result['reason'],'exited');self.assertEqual(messages[-1]['search']['optimality'],'unproven')
        self.assertEqual(messages[-1]['songComparisons'][1]['status'],'unfinished')

if __name__=='__main__':unittest.main()

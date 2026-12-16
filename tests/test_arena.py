"""Real public Arena inputs and existing growth sample; never live authentication."""
import copy,json,shutil,time,unittest,uuid
from pathlib import Path
from local_app.data import ROOT,Catalog
from local_app.server import Application
from local_app.updates import Updater,BUILD,IDENTITY,CLIENT
from local_app.resource import ComputeLease
from local_app.timeline import RemoteClock
from local_app.arena import catalog,view

OUT=ROOT/'build/test/p5-arena'
FIXTURE=ROOT/'build/test/p5-client110'
EXE=ROOT/'target/release/ON-Team.exe'

def transport(address,maximum):
    if address.startswith(BUILD+'?clock='):address=BUILD
    name='music-build.json' if address==BUILD else 'identity.json' if address==IDENTITY else 'game-client-manifest.json' if address==CLIENT else 'metadata.json' if '/team-builder/' in address else 'replay-manifest.json' if address.endswith('manifest.json') else 'deck-data.json' if address.endswith('deck-data.json') else None
    if not name:raise AssertionError(address)
    raw=(FIXTURE/name).read_bytes();assert len(raw)<=maximum
    return raw,json.loads((FIXTURE/(name+'.receipt.json')).read_bytes())['headers'],.1

class ArenaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.home=OUT/'tests'/uuid.uuid4().hex
        self.app=Application(self.home,binary=EXE,worker_args=['--compute'])
        self.original=copy.deepcopy(self.app.report)
        self.app.updater=Updater(self.app,self.app.store,transport);self.app.updater.run()
        self.assertEqual(self.app.updater.state()['phase'],'updated',self.app.updater.state())
        self.c=self.app.catalog
    def tearDown(self):
        self.assertEqual(self.app.report['snapshot']['eligible'],self.original['snapshot']['eligible'])
        self.app.close();self.app.media.thread.join(2)
        self.home.resolve().relative_to((OUT/'tests').resolve());shutil.rmtree(self.home)
    def parameters(self,rank=3):
        stage=view(self.c,self.app.updater.clock)
        league=next(l for l in stage['leagues'] if l['bandId']==1 and l['current'])
        song=next(s for s in self.c.songs if s['id'] in league['songIds'])
        return dict(mode='arena',goal='score',musicId=song['id'],scoreId=next(d['scoreId'] for d in song['difficulties'] if d['scoreId'] in league['scoreIds']),
                    arenaLeagueId=league['id'],arenaRegulationId=league['current']['id'],arenaRank=rank,budgetMs=3000)
    def fixed_members(self):
        members=[];characters=set()
        for g in self.app.report['snapshot']['eligible']['members']:
            card=self.c.metadata['members'][str(g['id'])]
            if card.get('bandId')==1 and card['characterId'] not in characters:
                members.append(g['id']);characters.add(card['characterId'])
            if len(members)==5:break
        self.assertEqual(len(members),5);return members
    def run_native(self,p):
        messages=[];metrics=self.app.execute(self.app.report,p,messages.append,wall=45)
        self.assertEqual(metrics['reason'],'exited',messages)
        result=next(v for v in messages if v['type']=='result')
        return result,metrics
    def test_source_projection_and_no_local_clock_or_old_table_fallback(self):
        a=view(self.c,self.app.updater.clock)
        self.assertTrue(a['supported']);self.assertEqual(len(a['leagues']),5)
        self.assertEqual(self.c.tables['MasterArenaMusic'],[])
        unknown=view(self.c,RemoteClock());self.assertTrue(all(l['current'] is None for l in unknown['leagues']))
        with self.assertRaisesRegex(ValueError,'校|时间'):self.c.normalize(self.parameters(),RemoteClock())
        m=copy.deepcopy(self.c.metadata);m['arena']['intl']['identity']['server']='jp'
        changed=copy.copy(self.c);changed.metadata=m
        self.assertFalse(catalog(changed)['supported'])
    def test_invalid_inputs_are_not_reinterpreted_as_free_or_challenge(self):
        p=self.parameters()
        for patch in (dict(goal='pt'),dict(goal='power'),dict(boost=0),dict(challengeConsumption=200),dict(arenaRank=True),dict(arenaRank=6),dict(arenaRegulationId=-1),dict(arenaLeagueId=True),dict(musicId=100118)):
            with self.subTest(patch=patch),self.assertRaises(ValueError):self.c.normalize({**p,**patch},self.app.updater.clock)
        p['arenaContext']={}
        with self.assertRaises(ValueError):self.c.normalize(p,self.app.updater.clock)
    def test_native_independently_rejects_changed_source_rule_band_and_currency(self):
        base=self.c.normalize(self.parameters(),self.app.updater.clock)
        for change in ('hash','identity','missions','band','time','pt'):
            p=copy.deepcopy(base)
            if change=='hash':p['arenaContext']['metadataSha256']='0'*64
            elif change=='identity':p['arenaContext']['identity']['server']='jp'
            elif change=='missions':p['arenaContext']['rule']['missions'][0]=4
            elif change=='band':p['arenaContext']['bandId']=2
            elif change=='time':p['arenaContext']['checkedAtMs']=0
            else:p['eventId']=4
            messages=[]
            with self.subTest(change=change),self.assertRaises(RuntimeError):self.app.execute(self.app.report,p,messages.append)
            self.assertFalse(any(m['type']=='result' for m in messages))
    def test_real_growth_fixed_ranks_and_foreign_band_guard(self):
        members=self.fixed_members();snaps=[r['id'] for r in self.app.report['snapshot']['eligible']['snaps'][:5]]
        evidence=[]
        for rank in (1,3,5):
            p={**self.c.normalize(self.parameters(rank),self.app.updater.clock),'operation':'fixed','members':members,'snaps':snaps}
            result,metrics=self.run_native(p);self.assertTrue(result['teams']);row=result['teams'][0]
            if row['meanScore'] is None:
                self.assertGreater(row['scoreInterval']['lower'],0);self.assertGreaterEqual(row['scoreInterval']['upper'],row['scoreInterval']['lower'])
            else:self.assertGreater(row['meanScore'],0)
            self.assertIsNone(row['estimatedPt']);self.assertIsNone(row['eventBonusPercent'])
            self.assertEqual(result['scene']['effectiveSongRules']['missions'],p['arenaContext']['rule']['missions'])
            evidence.append({'rank':rank,'result':result,'metrics':metrics})
        (OUT/'fixed-verification.json').write_text(json.dumps({'gameVerified':False,'source':'existing imported growth sample, not latest live login','runs':evidence},indent=2),encoding='utf-8')
        foreign=next(g['id'] for g in self.app.report['snapshot']['eligible']['members'] if self.c.metadata['members'][str(g['id'])].get('bandId')!=1)
        p['members'][0]=foreign
        with self.assertRaises(RuntimeError):self.app.execute(self.app.report,p,lambda m:None,wall=30)
    def test_search_cache_rank_separation_and_bounded_cancel(self):
        p=self.parameters();self.app.start(p)
        deadline=time.monotonic()+45
        while self.app.state()['job']['status']=='running' and time.monotonic()<deadline:time.sleep(.05)
        job=self.app.state()['job'];self.assertEqual(job['status'],'completed',job);self.assertTrue(job['result']['teams'])
        for t in job['result']['teams']:
            self.assertTrue(all(self.c.metadata['members'][str(i)]['bandId']==1 for i in t['members']))
        cached=self.app.start(p);self.assertTrue(cached['cacheHit'])
        p.update(arenaRank=1,budgetMs=30000);running=self.app.start(p);self.assertFalse(running['cacheHit'])
        started=time.monotonic();self.app.cancel(running['id'])
        while self.app.state()['job']['status']=='running' and time.monotonic()-started<5:time.sleep(.05)
        self.assertEqual(self.app.state()['job']['status'],'cancelled');self.assertIsNone(self.app.process)
        (OUT/'search-verification.json').write_text(json.dumps({'job':job,'cacheHit':True,'cancelMs':round((time.monotonic()-started)*1000),'realLoginAttempted':False},indent=2),encoding='utf-8')
    def test_scene_expiration_stops_and_cache_cannot_bypass_rotation(self):
        p=self.parameters();old=self.app.updater.clock.epoch
        self.app.updater.clock.epoch+=40*86400000
        with self.assertRaises(ValueError):self.app.start(p)
        self.app.updater.clock.epoch=old
        p=self.c.normalize(p,self.app.updater.clock);p['arenaContext']['rule']['endAt']=int(self.app.updater.clock.now())-1
        metrics=self.app.execute(self.app.report,p,lambda m:None)
        self.assertIn(metrics['reason'],('sceneExpired','exited'))

if __name__=='__main__':unittest.main()

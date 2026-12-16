"""1.1.0 public data and opt-in authentication contract. No live login."""
import copy,json,shutil,unittest,uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from local_app.data import ROOT,DATA,Catalog
from local_app.compatibility import validate_dataset
from local_app.server import Application
from local_app.resource import ComputeLease
from local_app.updates import Updater,BUILD,IDENTITY,CLIENT

FIXTURE=ROOT/'build/test/p5-client110'
EXE=ROOT/'target/release/ON-Team.exe'


@unittest.skipUnless(EXE.exists() and (FIXTURE/'deck-data.json').exists(),'private public fixture/build unavailable')
class Client110Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.path=FIXTURE/'tests'/uuid.uuid4().hex
        self.app=Application(self.path,binary=EXE,worker_args=['--compute']);self.app.experimental=True
        self.original=copy.deepcopy(self.app.report)
    def tearDown(self):
        self.app.close();self.app.media.thread.join(2);self.path.resolve().relative_to((FIXTURE/'tests').resolve());shutil.rmtree(self.path)
    def transport(self,address,maximum):
        if address.startswith(BUILD+'?clock='):address=BUILD
        if address==BUILD:name='music-build.json'
        elif address==IDENTITY:name='identity.json'
        elif address==CLIENT:name='game-client-manifest.json'
        elif '/team-builder/' in address:name='metadata.json'
        elif address.endswith('manifest.json'):name='replay-manifest.json'
        elif address.endswith('deck-data.json'):name='deck-data.json'
        else:raise AssertionError(address)
        raw=(FIXTURE/name).read_bytes();self.assertLessEqual(len(raw),maximum)
        h=json.loads((FIXTURE/(name+'.receipt.json')).read_bytes())['headers']
        return raw,h,.1
    def refresh(self):
        u=Updater(self.app,self.app.store,self.transport);u.run()
        self.assertEqual(u.state()['phase'],'updated',u.state());return self.app.catalog
    def test_public_update_two_guards_persistence_and_growth_preservation(self):
        c=self.refresh();self.assertEqual(c.sources['clientVersion'],'1.1.0');self.assertEqual(len(c.songs),93)
        self.assertEqual(len(c.cards['members']),74);self.assertEqual(len(c.cards['snaps']),77)
        self.assertTrue(self.app.validation['ready']);self.assertEqual(self.app.report['snapshot']['eligible'],self.original['snapshot']['eligible'])
        self.assertEqual(self.app.report['facts'],self.original['facts'])
        self.app.close();self.app=Application(self.path,binary=EXE,worker_args=['--compute']);self.app.experimental=True
        self.assertEqual(self.app.catalog.data_sha,c.data_sha);self.assertEqual(self.app.report['snapshot']['eligible'],self.original['snapshot']['eligible'])
    def test_unreviewed_client_schema_or_rule_still_rejected(self):
        baseline=json.loads(DATA.read_bytes());data=json.loads((FIXTURE/'deck-data.json').read_bytes())
        for mutation in ('client','rule','schema','domain'):
            d=copy.deepcopy(data)
            if mutation=='client':d['provenance']['client']['versionCode']=False
            elif mutation=='schema':d['master']['MasterEvent']['columns'].append('unknown')
            elif mutation=='domain':
                t=d['master']['MasterEvent'];t['rows'][0][t['columns'].index('_eventType')]=True
            else:next(r for r in d['master']['MasterParameter']['rows'] if r[0]=='music_type_base_bonus_rate')[-1]='UNREVIEWED'
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):validate_dataset(d,baseline)
            # Client provenance is validated at import. Rust consumes the normalized tables.
            if mutation=='client':continue
            invalid=self.path/'invalid.json';invalid.write_text(json.dumps(d),encoding='utf-8')
            messages=[]
            with self.subTest(native=mutation),self.assertRaises(RuntimeError):self.app.execute(self.app.report,{'operation':'validate'},messages.append,catalog=SimpleNamespace(path=invalid))
    def test_raw_client110_new_growth_remains_readonly_until_manual_confirmation(self):
        c=self.refresh();raw=json.loads((ROOT/'build/test/research/growth-exporter/synthetic-exclusive-output.json').read_bytes())
        raw['source']['clientVersion']='1.1.0';raw['growth']['memberCards'][0].update(masterId=72,cardRank=1,awakeCount=1)
        raw['growth']['supportCards'][0].update(masterId=76,cardRank=1)
        with patch('local_app.raw_growth.thresholds',side_effect=ValueError('offline')):
            preview=self.app.update_files('preview',{'text':json.dumps(raw),'name':'client110-offline.json'})
        self.assertFalse(preview['canCommit']);self.assertTrue(preview['rawReview']['records'])
        self.assertEqual(self.app.report['snapshot']['eligible'],self.original['snapshot']['eligible'])
    def test_real_owned_library_all_goals_and_current_event_free_challenge(self):
        c=self.refresh();event=next(e for e in c.events if e['id']==4);pair=event['challengeSongs'][0]
        song=next(s for s in c.songs if s['id']==pair['musicId']);evidence=[]
        for mode,goals in [('free',('power','score','pt')),('challenge',('score','pt'))]:
            for goal in goals:
                p=dict(mode=mode,goal=goal,eventId=event['id'],musicId=song['id'],scoreId=song['difficulties'][0]['scoreId'],budgetMs=3000)
                if mode=='free':p['boost']=0
                else:p.update(challengeMusicId=pair['challengeMusicId'],challengeConsumption=min(c.challenge_counts))
                messages=[];metrics=self.app.execute(self.app.report,p,messages.append,wall=35)
                self.assertEqual(metrics['reason'],'exited',messages[-1:]);result=next(v for v in messages if v['type']=='result')
                self.assertTrue(result['teams']);self.assertTrue(all(len(t['members'])==5 and len(t['snaps'])==5 for t in result['teams']))
                evidence.append({'mode':mode,'goal':goal,'result':result,'metrics':metrics})
        (FIXTURE/'calculation-verification.json').write_text(json.dumps({'gameVerified':False,'dataSha256':c.data_sha,'runs':evidence},indent=2),encoding='utf-8')
    def test_new_card_skills_execute_with_original_engine_synthetic_only(self):
        c=self.refresh();report=copy.deepcopy(self.app.report);s=report['snapshot']
        for kind,identities in [('members',[72,73,74]),('snaps',[75,76,77])]:
            for identity in identities:
                rules=c.edit_rules(kind,identity);row=dict(id=identity,level=min(rules['levels']),rank=max(rules['ranks']))
                if kind=='members':row.update(awake=min(rules['awake']),liveSkillLevel=max(rules['liveSkillLevel']),gekisouSkillLevel=min(rules['gekisouSkillLevel']))
                s['eligible'][kind].append(row);s['ownedFacts']['memberIds' if kind=='members' else 'snapIds'].append(identity)
        members=[72,73,74];characters={c.metadata['members'][str(i)]['characterId'] for i in members}
        for row in s['eligible']['members']:
            cid=c.metadata['members'][str(row['id'])]['characterId']
            if cid not in characters:members.append(row['id']);characters.add(cid)
            if len(members)==5:break
        snaps=[75,76,77,*[r['id'] for r in s['eligible']['snaps'][:2]]]
        evidence=[]
        for leader in (72,73,74):
            ordered=members.copy();index=ordered.index(leader);ordered[2],ordered[index]=ordered[index],ordered[2]
            messages=[];p=dict(operation='fixed',mode='free',goal='score',musicId=100001,scoreId=10000100,eventId=4,budgetMs=3000,boost=0,members=ordered,snaps=snaps)
            self.app.execute(report,p,messages.append,wall=35)
            result=next(v for v in messages if v['type']=='result');self.assertTrue(result['teams'])
            self.assertEqual(result['teams'][0]['leaderId'],leader)
            evidence.append({'leaderId':leader,'team':result['teams'][0]})
        (FIXTURE/'synthetic-skill-verification.json').write_text(json.dumps({'syntheticGrowthOnly':True,'gameVerified':False,'runs':evidence},indent=2),encoding='utf-8')


if __name__=='__main__':unittest.main()

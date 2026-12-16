import copy
import json
import shutil
import threading
import unittest
import urllib.error
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from local_app.compatibility import validate_master
from local_app.data import Catalog, DATA, ROOT
from local_app.public_builder import PublicRead, generate
from local_app.updates import IDENTITY, Store, Updater, sha, write_json


class FutureCompatibilityTests(unittest.TestCase):
    fixture = ROOT/'build/test/p29-trial/generated'

    @classmethod
    def setUpClass(cls):
        cls.baseline=json.loads(DATA.read_bytes())
        cls.catalog=Catalog(cls.fixture)

    def workspace(self):
        root=ROOT/'build/test/tmp'
        stage=root/('future-compat-'+uuid.uuid4().hex)
        stage.mkdir()
        assert stage.resolve().parent==root.resolve()
        self.addCleanup(shutil.rmtree,stage)
        return stage

    def future(self):
        data=copy.deepcopy(self.catalog.data)
        data['provenance']['client']={'versionName':'1.8.42','versionCode':321}
        data['provenance']['exporter']['version']='42.1.0'
        return data

    def test_client_only_update(self):
        validate_master(self.future(),self.baseline)

    def test_ordinary_skill_card_snap_score_and_event_additions(self):
        data=self.future()
        tables=data['master']
        def add(name, **values):
            table=tables[name]
            row=table['rows'][-1].copy()
            for field,value in values.items():row[table['columns'].index(field)]=value
            table['rows'].append(row)
        add('MasterLiveSkill',_id=10001)
        add('MasterLiveSkillEffect',_id=10001,_liveSkillID=10001,_effectValue=9500)
        add('MasterMemberCard',_id=10001,_liveSkillID=10001)
        add('MasterSupportCard',_id=10001)
        add('MasterLiveMusicScore',_id=99001000)
        add('MasterLiveMusic',_id=10001,_easyID=99001000)
        add('MasterEvent',_id=10001,_eventType=1)
        add('MasterEvent',_id=10002,_eventType=42)
        tables['MasterParameter']['rows'].insert(3,['future_interface_flag','Int32','1'])
        validate_master(data,self.baseline)
        tables['MasterLiveSkillEffect']['rows'][-1][tables['MasterLiveSkillEffect']['columns'].index('_skillEffectType')]=999999
        with self.assertRaisesRegex(ValueError,'MasterLiveSkillEffect'):
            validate_master(data,self.baseline)

    def test_appended_rank_thresholds_are_complete_and_ordered(self):
        data=self.future()
        table=data['master']['MasterLiveScoreRank']
        for rank,score in enumerate(range(0,6000,1000),start=2):
            table['rows'].append([12000+rank,90000,rank,score,score])
        validate_master(data,self.baseline)
        table['rows'][-1][3]=0
        with self.assertRaisesRegex(ValueError,'MasterLiveScoreRank'):
            validate_master(data,self.baseline)

    def test_names_can_lag_and_missing_metadata_survives_restart(self):
        stage=self.workspace()
        for name in ('deck-data.json','public-build.json','public-master-manifest.json'):
            (stage/name).write_bytes((self.fixture/name).read_bytes())
        previous=self.catalog.metadata
        metadata={'schema':previous['schema'],'identity':previous['identity'],
                  'songs':{**dict(list(previous['songs'].items())[:1]),'987654':{'musicId':987654}}}
        write_json(stage/'metadata.json',metadata)
        manifest={**self.catalog.manifest,'metadataSha256':sha((stage/'metadata.json').read_bytes())}
        write_json(stage/'bundle.json',manifest)
        loaded=Catalog(stage)
        self.assertEqual(len(loaded.songs),len(self.catalog.songs))
        self.assertEqual(loaded.playable,self.catalog.playable)
        self.assertTrue(any(song['name'].startswith('歌曲 #') for song in loaded.songs))
        self.assertTrue(next(event for event in loaded.events if event['id']==8)['trialSupported'])

    def test_public_builder_uses_cached_resources_with_no_names(self):
        stage=self.workspace()
        metadata={'schema':self.catalog.metadata['schema'],'identity':self.catalog.identity}
        write_json(stage/'metadata.json',metadata)
        def unavailable(url, _limit):
            raise AssertionError('unexpected network: '+url)
        reader=PublicRead(self.fixture.parent/'public-cache',unavailable,threading.Event(),lambda _:None)
        commit=self.catalog.data['provenance']['publicProjection']['masterCommit']
        manifest=generate(stage,None,self.catalog.identity,metadata,reader,commit=commit,previous=self.catalog)
        write_json(stage/'bundle.json',manifest)
        self.assertEqual(Catalog(stage).data['charts'],self.catalog.data['charts'])

    def test_name_service_outage_still_prepares_verified_calculation_inputs(self):
        store=Store(self.workspace()/'datasets')
        stage=store.root/'staging-optional-names';stage.mkdir()
        active=copy.copy(self.catalog);active.metadata={}
        update=Updater(SimpleNamespace(catalog=active),store,catalog_only=True)
        commit=active.data['provenance']['publicProjection']['masterCommit']
        cache=self.fixture.parent/'public-cache'
        read=PublicRead.get

        def offline(reader,url,*args,**kwargs):
            if url==IDENTITY:
                reader.receipts.append({'headers':{},'url':url,'elapsedSeconds':.1})
                return json.dumps({'schema':'haneoka-resource-release-identity-v1',**active.identity}).encode()
            if '/team-builder/' in url:
                raise urllib.error.URLError('fixture unavailable')
            reader.root=cache
            return read(reader,url,*args,**kwargs)

        def no_network(url,limit):self.fail('unexpected network: '+url)
        update.transport=no_network
        with patch('local_app.public_builder.latest_master_commit',return_value=commit), \
                patch.object(PublicRead,'get',offline),patch.object(update,'public_git_clock'):
            update.public_git_candidate(stage)
        self.assertEqual(update.prepared.data['charts'],active.data['charts'])
        self.assertTrue(all(s['name'].startswith('歌曲 #') for s in update.prepared.songs))

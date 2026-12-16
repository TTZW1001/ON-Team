"""Checks at public network/file and dataset activation boundaries; no login."""
import copy,hashlib,json,shutil,threading,unittest,uuid
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from local_app.public_builder import COMMITS,PublicRead,generate
from local_app.data import Catalog,ROOT
from local_app.updates import Store,Updater,IDENTITY,CLIENT

OUT=ROOT/'build/test/p7-data'

class PublicBuilderTests(unittest.TestCase):
    def setUp(self):
        self.root=OUT/'tests'/uuid.uuid4().hex;self.root.mkdir(parents=True)
    def tearDown(self):
        self.root.resolve().relative_to((OUT/'tests').resolve());shutil.rmtree(self.root)
    def test_receipts_pin_release_blob_and_bytes_and_cache(self):
        body=b'{"test":1}';blob=hashlib.sha1(b'blob 10\0'+body).hexdigest()
        identity={'releaseId':'r-test','sourceId':'v-test'}
        transport=lambda u,n:(body,{'X-Haneoka-Release-Id':'r-test','X-Haneoka-Source-Id':'v-test'},.1)
        reader=PublicRead(self.root,transport,threading.Event(),lambda s:None)
        self.assertEqual(reader.get('https://haneoka.org/test',99,blob=blob,identity=identity),body)
        with patch.object(reader,'transport',side_effect=AssertionError('unexpected network')):
            self.assertEqual(reader.get('https://haneoka.org/test',99,blob=blob,identity=identity),body)
        for options in ({'blob':'0'*40},{'expected':'0'*64},{'identity':{**identity,'sourceId':'wrong'}}):
            with self.subTest(options=options),self.assertRaises(ValueError):reader.get('https://haneoka.org/test',99,**options)
    def test_cancel_and_bad_cache_cannot_be_used_as_valid_input(self):
        stop=threading.Event();reader=PublicRead(self.root,lambda u,n:(b'valid',{},.1),stop,lambda s:None)
        reader.get('https://haneoka.org/a',10)
        next(self.root.glob('*.data')).write_bytes(b'changed')
        with patch.object(reader,'transport',return_value=(b'valid',{},.1)) as fetch:
            self.assertEqual(reader.get('https://haneoka.org/a',10),b'valid');self.assertEqual(fetch.call_count,1)
        stop.set()
        with self.assertRaisesRegex(ValueError,'停止'):reader.get('https://haneoka.org/a',10)
    def test_current_public_dataset_and_old_chart_parity(self):
        catalog=Catalog(OUT/'generated');old=json.loads((ROOT/'build/test/p5-update-repair/public/deck-data.json').read_bytes())
        self.assertEqual(len(catalog.cards['members']),75);self.assertEqual(len(catalog.songs),94)
        previous={c['scoreId']:c for c in old['charts']};changed=[]
        for chart in catalog.data['charts']:
            if chart['scoreId'] not in previous:continue
            for name in ('notes','skillEvents','fevers'):
                if chart[name]!=previous[chart['scoreId']][name]:changed.append((chart['scoreId'],name))
        self.assertEqual(changed,[])
        old_lengths=old['provenance']['replay']['musicLengthsMs'];lengths=catalog.data['provenance']['replay']['musicLengthsMs']
        self.assertEqual({k:v for k,v in lengths.items() if k in old_lengths},old_lengths)
    def test_tampered_projection_rolls_back(self):
        store=Store(self.root/'datasets');good=Catalog(OUT/'generated');key=hashlib.sha256((good.data_sha+good.metadata_sha).encode()).hexdigest()
        dest=store.root/key;shutil.copytree(OUT/'generated',dest);candidate=Catalog(dest);store.commit(candidate)
        # previous is a separate verified bundle, not a disabled compatibility gate.
        other='0'*64;shutil.copytree(dest,store.root/other);store.commit(Catalog(store.root/other))
        (store.root/other/'public-build.json').write_text('{}')
        restored=store.load();self.assertEqual(restored.data_sha,good.data_sha);self.assertEqual(restored.path.parent,dest)
        self.assertIsNotNone(store.recovery)
    def test_unknown_rules_still_rejected(self):
        data=json.loads((OUT/'generated/deck-data.json').read_bytes());base=json.loads((ROOT/'build/baseline/public/deck-data.json').read_bytes())
        from local_app.compatibility import validate_dataset
        table=data['master']['MasterGekisouSkillEffect'];table['rows'][-1][table['columns'].index('_skillEffectType')]=999999
        with self.assertRaisesRegex(ValueError,'规则表变化'):validate_dataset(data,base)
    def test_refresh_reuses_verified_charts_and_checks_rules_before_assets(self):
        from nnnotes.musicdata import deckdata
        fixture=OUT/'generated'
        previous=Catalog(fixture)
        client=json.loads((fixture/'game-client-manifest.json').read_bytes())
        commit=previous.data['provenance']['publicProjection']['masterCommit']
        progress=[]
        shutil.copyfile(fixture/'metadata.json',self.root/'metadata.json')
        # Use the actual version-pinned assets captured with this public fixture.
        reader=PublicRead(OUT/'public-cache',lambda *_:self.fail('unexpected network'),threading.Event(),progress.append)
        with patch.object(deckdata,'chart_record',side_effect=AssertionError('unexpected conversion')):
            identity={**previous.identity,'releaseId':'r-'+'f'*20}
            generate(self.root,client,identity,{**previous.metadata,'identity':identity},reader,commit=commit,previous=previous)
        result=json.loads((self.root/'deck-data.json').read_bytes())
        proof=json.loads((self.root/'public-build.json').read_bytes())
        self.assertEqual(result['provenance']['publicProjection']['haneokaIdentity'],identity)
        self.assertEqual(proof['reusedResourcesFrom']['identity'],previous.identity)
        self.assertTrue(result['charts']==previous.data['charts'])
        self.assertTrue(result['master']==previous.data['master'])
        self.assertTrue(result['provenance']['replay']==previous.data['provenance']['replay'])
        self.assertFalse(any('/assets/' in r['url'] or '/runtime/' in r['url'] or '/sources/' in r['url'] for r in reader.receipts))
        self.assertFalse(any('谱面' in message or '时长' in message for message in progress))

        read_master=deckdata.read_master
        omitted=set()
        def missing_sound(*args):
            tables,hashes=read_master(*args)
            sound_id=tables['MasterLiveMusic'][-1]['_musicSoundID']
            tables['MasterSound']=[r for r in tables['MasterSound'] if r['_id']!=sound_id]
            for row in tables['MasterLiveMusic']:
                if row['_musicSoundID']==sound_id:
                    omitted.update(row[key] for key in ('_easyID','_normalID','_hardID','_expertID'))
            return tables,hashes
        with patch.object(deckdata,'read_master',side_effect=missing_sound):
            generate(self.root,client,previous.identity,previous.metadata,reader,commit=commit,previous=previous)
        partial=json.loads((self.root/'deck-data.json').read_bytes())
        self.assertEqual(set(partial['provenance']['publicProjection']['missingScoreIds']),omitted)
        self.assertEqual({row['scoreId'] for row in result['charts']}-
                         {row['scoreId'] for row in partial['charts']},omitted)

        def changed_master(*args):
            tables,hashes=read_master(*args)
            tables['MasterParameter'][next(i for i,r in enumerate(tables['MasterParameter'])
                                           if r['_id']=='music_type_base_bonus_rate')]['_value']='9999'
            return tables,hashes
        with patch.object(deckdata,'read_master',side_effect=changed_master), patch(
            'local_app.public_builder.duration',side_effect=AssertionError('timing requested before rule validation')
        ):
            with self.assertRaisesRegex(ValueError,'规则表变化.*MasterParameter'):
                generate(self.root,client,previous.identity,previous.metadata,reader,commit=commit)
    def test_first_use_without_account_prepares_public_projection(self):
        self.prepare_public(False)
    def test_same_master_and_resources_reuses_verified_projection(self):
        self.prepare_public(True)
    def test_git_projection_reuses_only_the_same_verified_inputs(self):
        fixture=ROOT/'build/test/p29-trial/generated'
        catalog=Catalog(fixture)
        identity=catalog.identity
        commit=catalog.data['provenance']['publicProjection']['masterCommit']
        receipts={'Date':'Sat, 21 Nov 2026 01:55:00 GMT',
                  'X-Haneoka-Release-Id':identity['releaseId'],'X-Haneoka-Source-Id':identity['sourceId']}
        latest=commit
        release=identity
        calls=[]
        def transport(address,maximum):
            calls.append(address)
            if address==IDENTITY:
                raw=json.dumps({'schema':'haneoka-resource-release-identity-v1',**release}).encode()
            elif address==COMMITS:
                raw=json.dumps([{'sha':latest}]).encode()
            else:
                raw=json.dumps({**catalog.metadata,'identity':release},ensure_ascii=False).encode()
            return raw,{**receipts,'X-Haneoka-Release-Id':release['releaseId']},.1
        store=Store(self.root/'datasets')
        updater=Updater(SimpleNamespace(catalog=catalog),store,transport,catalog_only=True)
        stage=store.root/'staging-git';stage.mkdir()
        with patch('local_app.public_builder.generate',side_effect=RuntimeError('conversion requested')) as generate:
            updater.public_git_candidate(stage)
            self.assertIs(updater.prepared,catalog)
            self.assertEqual(updater.state()['phase'],'prepared')
            generate.assert_not_called()
            self.assertFalse(any('team-builder' in address for address in calls))
            latest='f'*40
            with self.assertRaisesRegex(RuntimeError,'conversion requested'):
                updater.public_git_candidate(stage)
            self.assertEqual(generate.call_args.kwargs['commit'],latest)
            latest=commit
            release={**identity,'releaseId':'r-'+'f'*20}
            with self.assertRaisesRegex(RuntimeError,'conversion requested'):
                updater.public_git_candidate(stage)
    def prepare_public(self,reuse):
        fixture=OUT/'generated';manifest=json.loads((fixture/'bundle.json').read_bytes());identity=manifest['identity'];calls=[]
        def transport(url,maximum):
            calls.append(url);name='identity.json' if url==IDENTITY else 'game-client-manifest.json' if url==CLIENT else 'metadata.json'
            return (fixture/name).read_bytes(),{'X-Haneoka-Release-Id':identity['releaseId'],'X-Haneoka-Source-Id':identity['sourceId']},.1
        store=Store(self.root/'datasets');app=SimpleNamespace(catalog=Catalog(fixture) if reuse else Catalog())
        updater=Updater(app,store,transport,catalog_only=True);stage=store.root/'staging-test';stage.mkdir()
        def build(stage,*args,**kwargs):
            for name in ('deck-data.json','public-build.json'):shutil.copyfile(fixture/name,stage/name)
            return manifest
        with patch('local_app.public_builder.generate',side_effect=AssertionError('unexpected regeneration') if reuse else build) as generated:
            updater.public_candidate(stage)
            self.assertEqual(generated.call_count,0 if reuse else 1)
        self.assertEqual(updater.state()['phase'],'prepared');self.assertEqual(updater.prepared.data_sha,manifest['dataSha256'])
        self.assertFalse((store.root/'active.json').exists());self.assertEqual(len(calls),3)

if __name__=='__main__':unittest.main()

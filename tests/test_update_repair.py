"""The October 31 public release: exact compatibility proof, no game login."""
import copy,json,shutil,unittest,uuid
from types import SimpleNamespace
from local_app.data import ROOT,DATA
from local_app.server import Application
from local_app.updates import Updater,BUILD,IDENTITY,CLIENT
from local_app.compatibility import validate_dataset
from local_app.resource import ComputeLease

OUT=ROOT/'build/test/p5-update-repair'
PUBLIC=OUT/'public'

def transport(address,maximum):
    if address.startswith(BUILD+'?clock='):address=BUILD
    receipts=json.loads((PUBLIC/'receipts.json').read_bytes())
    receipt=next(r for r in receipts if r['url']==address)
    name='music-build.json' if address==BUILD else 'identity.json' if address==IDENTITY else 'game-client-manifest.json' if address==CLIENT else 'metadata.json' if '/team-builder/' in address else 'deck-data.json' if address.endswith('deck-data.json') else 'replay-manifest.json'
    raw=(PUBLIC/name).read_bytes();assert len(raw)<=maximum
    return raw,receipt['headers'],.1

class PublicUpdateRepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.lease=ComputeLease();cls.lease.__enter__()
    @classmethod
    def tearDownClass(cls):cls.lease.__exit__()
    def setUp(self):
        self.home=OUT/'tests'/uuid.uuid4().hex
        self.app=Application(self.home,binary=ROOT/'target/release/ON-Team.exe',worker_args=['--compute'])
    def tearDown(self):
        self.app.close();self.app.media.thread.join(2)
        self.home.resolve().relative_to((OUT/'tests').resolve());shutil.rmtree(self.home)
    def test_current_public_release_updates_and_native_preserves_actual_growth(self):
        before=copy.deepcopy(self.app.report['snapshot']['eligible'])
        u=Updater(self.app,self.app.store,transport);u.run()
        self.assertEqual(u.state()['phase'],'updated',u.state())
        self.assertTrue(self.app.validation['ready'])
        self.assertEqual(self.app.report['snapshot']['eligible'],before)
        self.assertEqual(self.app.catalog.sources['resourceVersion'],'1.1.0.104.a8170ed6')
        from local_app.arena import view
        arena=view(self.app.catalog,u.clock)
        self.assertTrue(arena['supported']);self.assertTrue(any(l['current'] for l in arena['leagues']))
    def test_review_is_exact_and_unknown_parameter_still_fails_both_guards(self):
        old=json.loads((ROOT/'build/test/p5-client110/deck-data.json').read_bytes())
        data=json.loads((PUBLIC/'deck-data.json').read_bytes())
        a={r[0]:r for r in old['master']['MasterParameter']['rows']}
        b={r[0]:r for r in data['master']['MasterParameter']['rows']}
        changes={key for key in a.keys()|b.keys() if a.get(key)!=b.get(key)}
        self.assertEqual(changes,{'client_version_required','client_version_recommended'})
        self.assertTrue(all(b[k]==[k,'String','1.1.0'] for k in changes))
        validate_dataset(data,json.loads(DATA.read_bytes()))
        next(r for r in data['master']['MasterParameter']['rows'] if r[0]=='music_type_base_bonus_rate')[-1]='UNREVIEWED'
        with self.assertRaisesRegex(ValueError,'MasterParameter'):validate_dataset(data,json.loads(DATA.read_bytes()))
        path=self.home/'unreviewed.json';path.write_text(json.dumps(data),encoding='utf-8');messages=[]
        with self.assertRaises(RuntimeError):self.app.execute(self.app.report,{'operation':'validate'},messages.append,catalog=SimpleNamespace(path=path))
        self.assertTrue(any('未审核规则表变更：MasterParameter' in m.get('message','') for m in messages))

if __name__=='__main__':unittest.main()

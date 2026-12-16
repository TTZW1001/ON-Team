"""Actual stale-ownership regression, plus isolated manual-edit/merge cases."""
import copy,json,shutil,unittest,uuid
from pathlib import Path
from local_app.cultivation import Journal
from local_app.library_updates import merge
from local_app.data import ROOT,Catalog

OUT=ROOT/'build/test/p7-instruments'

@unittest.skipUnless((OUT/"before/cultivation.json").is_file(),"Historical cultivation journal unavailable (private)")
class InstrumentImportTests(unittest.TestCase):
    def setUp(self):
        self.home=OUT/'unit'/uuid.uuid4().hex;self.home.mkdir(parents=True)
        self.saved=json.loads((OUT/'before/cultivation.json').read_bytes())
        self.path=self.home/'cultivation.json'
    def tearDown(self):
        self.home.resolve().relative_to((OUT/'unit').resolve());shutil.rmtree(self.home)
    def journal(self,data=None):
        self.path.write_text(json.dumps(data or self.saved),encoding='utf-8')
        return Journal(self.path,(data or self.saved)['currentReport'])
    def test_legacy_confirmations_repaired_without_touching_actual_card_edits(self):
        j=self.journal();before=copy.deepcopy(j.data['currentReport']);report,data=j.reconcile_imported_items(before)
        changed=data['history'][-1]['changes'];self.assertEqual(len(changed),20)
        self.assertEqual(report['snapshot']['eligible'],before['snapshot']['eligible'])
        self.assertEqual(report['facts'],before['facts'])
        self.assertEqual(report['manualItemOverrides'],[])
        self.assertEqual(next(r for r in report['snapshot']['player']['bandItemFacts']['values'] if r['id']==104),{'id':104,'owned':True,'level':3})
        source={r['id']:r for r in report['facts']['player']['bandItemFacts']['values']}
        self.assertEqual({r['id']:r for r in report['snapshot']['player']['bandItemFacts']['values']},source)
        j.commit(data,self.home/'account.json');self.assertIsNone(j.reconcile_imported_items(report))
    def test_legacy_actual_instrument_editor_operation_is_preserved(self):
        saved=copy.deepcopy(self.saved);row=next(r for r in saved['currentReport']['snapshot']['player']['bandItemFacts']['values'] if r['id']==104)
        row.update(owned=True,level=2)
        saved['history'].append({'operation':'edit','changes':[{'kind':'bandItems','id':104,'fields':{'level':{'before':3,'after':2}}}]})
        j=self.journal(saved);report,data=j.reconcile_imported_items(j.data['currentReport'])
        self.assertEqual(report['manualItemOverrides'],[104]);self.assertEqual(len(data['history'][-1]['changes']),19)
        self.assertEqual(next(r['level'] for r in report['snapshot']['player']['bandItemFacts']['values'] if r['id']==104),2)
    def test_manual_instrument_undo_redo_and_restore_track_override(self):
        j=self.journal();report,data=j.reconcile_imported_items(j.data['currentReport']);j.commit(data,self.home/'account.json')
        patch={'format':'ournotes-team-up.cultivation-overrides/1','baseRevision':report['snapshot']['revision'],
            'changes':[{'kind':'bandItems','id':104,'fields':{'owned':False,'level':None}}]}
        report,data=j.stage(report,patch);j.commit(data,self.home/'account.json');self.assertEqual(report['manualItemOverrides'],[104])
        self.assertIsNone(j.reconcile_imported_items(report))
        for op,expected in [('undo',[]),('redo',[104]),('restore',[])]:
            report,data=j.stage(report,{'operation':op,'baseRevision':report['snapshot']['revision']});j.commit(data,self.home/'account.json')
            self.assertEqual(report['manualItemOverrides'],expected)
    def test_import_replaces_manual_instrument_and_clears_override(self):
        j=self.journal();old,data=j.reconcile_imported_items(j.data['currentReport']);j.commit(data,self.home/'account.json')
        old,data=j.stage(old,{'format':'ournotes-team-up.cultivation-overrides/1','baseRevision':old['snapshot']['revision'],
            'changes':[{'kind':'bandItems','id':104,'fields':{'owned':True,'level':2}}]})
        incoming=copy.deepcopy(old);incoming['snapshot']=copy.deepcopy(incoming['facts'])
        next(r for r in incoming['facts']['player']['bandItemFacts']['values'] if r['id']==101)['level']=5
        catalog=Catalog(next((OUT/'before/datasets').glob('[a-f0-9]'*64)))
        result,_=merge(old,incoming,catalog)
        rows={r['id']:r for r in result['snapshot']['player']['bandItemFacts']['values']}
        self.assertEqual(rows[101]['level'],5);self.assertEqual(rows[104]['level'],3)
        self.assertEqual(result['snapshot']['eligible'],old['snapshot']['eligible'])
        self.assertEqual(result['manualItemOverrides'],[])
    def test_missing_incoming_instrument_is_not_deleted_or_guessed(self):
        j=self.journal();old,data=j.reconcile_imported_items(j.data['currentReport'])
        incoming=copy.deepcopy(old);incoming['facts']['player']['bandItemFacts']['values']=[]
        catalog=Catalog(next((OUT/'before/datasets').glob('[a-f0-9]'*64)))
        result,_=merge(old,incoming,catalog)
        self.assertEqual(result['snapshot']['player']['bandItemFacts']['values'],old['snapshot']['player']['bandItemFacts']['values'])

if __name__=='__main__':unittest.main()

"""Independent, atomic cultivation journal. Original OtoNote bytes are never written."""
import copy
from datetime import datetime, timezone
import json
import uuid
from pathlib import Path
from adapters.cultivation import apply_overrides
from adapters.otonote import InputError

FORMAT="ournotes-team-up.cultivation-journal/2"
LEGACY="ournotes-team-up.cultivation-journal/1"

def original_items(report):
    original=copy.deepcopy(report['facts']['player']['bandItemFacts'])
    known={r['id'] for r in original['values']}
    original['values'].extend(copy.deepcopy(r) for r in report['snapshot']['player']['bandItemFacts']['values'] if r['id'] not in known)
    original['coverage']=report['snapshot']['player']['bandItemFacts']['coverage']
    return original

def account_growth(player):
    return {key:player[key] for key in ('characterRanks','characterTotalRank','vipRank')}

def capture(report):return copy.deepcopy({'eligible':report['snapshot']['eligible'],'bandItemFacts':report['snapshot']['player']['bandItemFacts'],
    'manualItemOverrides':report.get('manualItemOverrides',[]),'accountGrowth':account_growth(report['snapshot']['player'])})

def original_account(report):
    player=account_growth(report['facts']['player'])
    current=report['snapshot']['player']
    if player['characterRanks']['values']==current['characterRanks']['values']:
        player['characterRanks']=current['characterRanks']
        player['characterTotalRank']=current['characterTotalRank']
    return copy.deepcopy(player)

def original_state(data):
    return {'eligible':data['originalEligible'],'bandItemFacts':data['originalItems'],
            'manualItemOverrides':[],'accountGrowth':data['originalAccountGrowth']}

def item_overrides(report,history):
    """Only editor operations are manual edits; old ownership confirmations are not."""
    explicit=report.get('manualItemOverrides')
    if explicit is not None:return list(explicit)
    edited={c['id'] for h in history if h.get('operation') in ('edit','undo','redo') for c in h.get('changes',[]) if c['kind']=='bandItems'}
    baseline={r['id']:r for r in original_items(report)['values']}
    return sorted(r['id'] for r in report['snapshot']['player']['bandItemFacts']['values'] if r['id'] in edited and r!=baseline.get(r['id']))

def atomic(path,value):
    temporary=path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value,ensure_ascii=False),encoding="utf-8");temporary.replace(path)

def create(report):
    original=copy.deepcopy(report["facts"]["eligible"])
    result={"format":FORMAT,"sourceSha256":report["source"]["sha256"],"originalEligible":original,
        "originalItems":original_items(report),"originalAccountGrowth":original_account(report),
        "currentReport":copy.deepcopy(report),"undo":[],"redo":[],"history":[]}
    baseline=original_state(result)
    if baseline!=capture(report):result['undo']=[baseline]
    return result

class Journal:
    def __init__(self,path,report):
        self.path=path
        if path.exists():
            self.data=json.loads(path.read_bytes())
            d=self.data
            if d.get("format") not in (FORMAT,LEGACY) or d["sourceSha256"]!=d["currentReport"]["source"]["sha256"] or d["originalEligible"]!=d["currentReport"]["facts"]["eligible"]:
                raise ValueError("独立养成修订记录损坏；请保留文件并恢复备份，不自动覆盖")
        else:self.data=create(report);atomic(self.path,self.data)
        # Previous journals only held card states. No instrument edits existed in that format.
        self.data.setdefault('originalItems',original_items(self.data['currentReport']))
        self.data.setdefault('originalAccountGrowth',original_account(self.data['currentReport']))
        self.data['format']=FORMAT
        self.data['currentReport']['manualItemOverrides']=item_overrides(self.data['currentReport'],self.data['history'])
        for key in ('undo','redo'):
            self.data[key]=[v if 'eligible' in v else {'eligible':v,'bandItemFacts':copy.deepcopy(self.data['originalItems'])} for v in self.data[key]]
            for state in self.data[key]:
                state.setdefault('manualItemOverrides',[])
                state.setdefault('accountGrowth',copy.deepcopy(account_growth(self.data['currentReport']['snapshot']['player'])))
    def info(self):
        d=self.data
        return {"canUndo":bool(d["undo"]),"canRedo":bool(d["redo"]),
            "modified":capture(d['currentReport'])!=original_state(d),
            "history":d["history"][-30:],"sourceSha256":d["sourceSha256"]}
    def stage(self,report,request,catalog=None):
        if not isinstance(request,dict) or request.get("baseRevision")!=report["snapshot"]["revision"]:
            raise InputError("卡库已变化，请重新打开卡牌后保存")
        d=copy.deepcopy(self.data);operation=request.get("operation","edit")
        if len(d["history"])>=5000:raise InputError("养成修订记录已达上限，请先备份记录并重新导入卡库")
        before=capture(report)
        baseline=original_state(d)
        result=copy.deepcopy(report)
        if operation=="edit":
            result=apply_overrides(report,request)
            originals={r['id']:r for r in d['originalItems']['values']}
            result['manualItemOverrides']=sorted(r['id'] for r in result['snapshot']['player']['bandItemFacts']['values']
                if r['id'] in result.get('manualItemOverrides',[]) and r!=originals.get(r['id']))
            if capture(result)==before:raise InputError("养成没有变化，无需保存")
            d["undo"].append(before);d["redo"]=[]
        elif operation in ("batch","archive"):
            from local_app.manual import batch,restore
            if operation=="batch":batch(catalog,result,request)
            else:restore(catalog,result,request["text"])
            if capture(result)==before:raise InputError("卡库没有变化")
            d["undo"].append(before);d["redo"]=[]
        elif operation in ("undo","redo","restore"):
            if set(request)!={"baseRevision","operation"}:raise InputError("养成操作包含未支持字段")
            if operation=="restore":
                if before==baseline:raise InputError("当前已是原始养成")
                after=copy.deepcopy(baseline);d["undo"].append(before);d["redo"]=[]
            else:
                source,target=("undo","redo") if operation=="undo" else ("redo","undo")
                if not d[source]:raise InputError("没有可"+("撤销" if operation=="undo" else "重做")+"的修订")
                after=d[source].pop();d[target].append(before)
            result["snapshot"]["eligible"]=after['eligible']
            result['snapshot']['player']['bandItemFacts']=after['bandItemFacts']
            result['snapshot']['player'].update(after['accountGrowth'])
            result['manualItemOverrides']=after.get('manualItemOverrides',[])
            result.pop("manualCultivation",None)
        else:raise InputError("养成修订操作不支持")
        for key in ["undo","redo"]:d[key]=d[key][-100:]
        from local_app.manual import sync_counts
        sync_counts(result)
        after=capture(result)
        changes=[]
        for kind in ["members","snaps","bandItems"]:
            previous={r['id']:r for r in (before['bandItemFacts']['values'] if kind=='bandItems' else before['eligible'][kind])}
            for row in (after['bandItemFacts']['values'] if kind=='bandItems' else after['eligible'][kind]):
                fields={k:{"before":previous.get(row['id'],{}).get(k),"after":v} for k,v in row.items() if k!="id" and v!=previous.get(row['id'],{}).get(k)}
                if fields:changes.append({"kind":kind,"id":row["id"],"fields":fields})
        prior,next_growth=before['accountGrowth'],after['accountGrowth']
        old_ranks={r['id']:r['value'] for r in prior['characterRanks']['values']}
        new_ranks={r['id']:r['value'] for r in next_growth['characterRanks']['values']}
        for character in sorted(old_ranks.keys()|new_ranks.keys()):
            if old_ranks.get(character)!=new_ranks.get(character):
                changes.append({'kind':'characterRanks','id':character,'fields':{
                    'value':{'before':old_ranks.get(character),'after':new_ranks.get(character)}}})
        if prior['vipRank']!=next_growth['vipRank']:
            changes.append({'kind':'tgw','id':0,'fields':{'value':{'before':prior['vipRank'],'after':next_growth['vipRank']}}})
        identity=uuid.uuid4().hex
        result["snapshot"]["revision"]=report["facts"]["revision"]+":local:"+identity
        d["history"].append({"id":identity,"operation":operation,"at":datetime.now(timezone.utc).isoformat(),
            "baseRevision":report["snapshot"]["revision"],"revision":result["snapshot"]["revision"],"changes":changes})
        d["currentReport"]=result
        return result,d
    def reconcile_imported_items(self,report):
        """Repair stale implicit ownership only. Caller must validate before saving."""
        result=copy.deepcopy(report);manual=set(result.get('manualItemOverrides',[]))
        observations={r['id']:r for r in result['facts']['player']['bandItemFacts']['values']}
        changes=[]
        for row in result['snapshot']['player']['bandItemFacts']['values']:
            source=observations.get(row['id'])
            if row['id'] in manual or source is None or type(source.get('owned'))is not bool:continue
            if source['owned'] and (type(source.get('level'))is not int or source['level']<1):continue
            fields={f:{'before':row.get(f),'after':source.get(f)} for f in ('owned','level') if row.get(f)!=source.get(f)}
            if fields:
                changes.append({'kind':'bandItems','id':row['id'],'fields':fields});row.update(owned=source['owned'],level=source.get('level'))
        if not changes:return None
        d=copy.deepcopy(self.data);identity=uuid.uuid4().hex
        d['undo'].append(capture(report));d['undo']=d['undo'][-100:];d['redo']=[]
        result['snapshot']['revision']=report['facts']['revision']+':import-repair:'+identity
        d['history'].append({'id':identity,'operation':'importRepair','at':datetime.now(timezone.utc).isoformat(),
            'baseRevision':report['snapshot']['revision'],'revision':result['snapshot']['revision'],'changes':changes})
        d['currentReport']=result
        return result,d
    def commit(self,data,report_path):
        # Journal is authoritative. account.json is the engine projection and can be rebuilt.
        data=copy.deepcopy(data)
        data['format']=FORMAT
        data.setdefault('originalItems',original_items(data['currentReport']))
        data.setdefault('originalAccountGrowth',original_account(data['currentReport']))
        for key in ('undo','redo'):
            data[key]=[v if 'eligible' in v else {'eligible':v,'bandItemFacts':copy.deepcopy(data['originalItems'])} for v in data[key]]
            for state in data[key]:
                state.setdefault('accountGrowth',copy.deepcopy(account_growth(data['currentReport']['snapshot']['player'])))
        previous=self.data
        previous_raw=self.path.read_bytes() if self.path.exists() else None
        atomic(self.path,data)
        try:atomic(report_path,data["currentReport"])
        except Exception:
            if previous_raw is None:atomic(self.path,previous)
            else:
                temporary=self.path.with_suffix('.tmp');temporary.write_bytes(previous_raw);temporary.replace(self.path)
            raise
        self.data=data
    def backup_repair(self,report_path):
        folder=self.path.parent/'import-repair-backups'
        folder.mkdir(exist_ok=True)
        if folder.is_symlink() or getattr(folder.lstat(),'st_file_attributes',0)&0x400:raise ValueError('乐器修复备份目录无效，未修改卡库')
        key=uuid.uuid4().hex
        for path,label in ((self.path,'cultivation'),(Path(report_path),'account')):
            if path.exists():
                with (folder/(key+'.'+label+'.json')).open('xb') as stream:stream.write(path.read_bytes())
    def reset(self,report,report_path):
        if self.data["history"] or self.data["undo"]:
            archive=self.path.parent/"cultivation-history";archive.mkdir(exist_ok=True)
            atomic(archive/(uuid.uuid4().hex+".json"),self.data)
        self.commit(create(report),report_path)

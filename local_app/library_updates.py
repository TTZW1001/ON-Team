"""Local, preview-only OtoNote file updates. No account authentication or HTTP client."""
from __future__ import annotations
import copy
import hashlib
import json
import os
import re
from pathlib import Path
import uuid
from datetime import datetime,timezone
from adapters.otonote import InputError,_pairs
from local_app.onboarding import read_profile
from local_app.cultivation import create

FIELDS={"level":"等级","rank":"觉醒星数","awake":"特训阶段","liveSkillLevel":"普通技能等级","gekisouSkillLevel":"激奏技能等级"}

def validation_problem(validation,catalog):
    """Translate native diagnostics without dumping snapshots or internal text."""
    messages=[]
    for issue in [*validation.get('errors',[]),*validation.get('missing',[])]:
        path=issue.get('path','');code=issue.get('code','')
        card=re.fullmatch(r'eligible\.(members|snaps)\[(\d+)\](?:\.(\w+))?',path)
        if card:
            kind,identity,field=card.groups();item=catalog.cards[kind].get(identity,{})
            name=' · '.join(v for v in (item.get('character'),item.get('name')) if v) or ('成员卡' if kind=='members' else '留影')+' #'+identity
            reason='等级与经验记录不一致' if code=='cultivation_conflict' else '等级超过当前特训／突破上限' if code=='level_cap' else FIELDS.get(field,'养成')+'缺失或超出当前游戏资料允许范围'
            messages.append(name+'：'+reason)
        elif path.startswith('player.character'):messages.append('角色评级记录缺失或互相矛盾')
        elif path.startswith('player.band'):messages.append('部分乐器的拥有状态或等级尚未确定')
        elif path=='player.vipRank':messages.append('TGW 等级尚未确定或超出允许范围')
        else:messages.append('部分养成记录暂未通过游戏资料检查')
    detail='；'.join(dict.fromkeys(messages[:3])) or '尚有必要养成信息未取得'
    return '卡库没有更新：'+detail+'。原卡库已保留，可以继续用原卡库配队。'

def digest(raw):return hashlib.sha256(raw).hexdigest()
def fingerprint(report):
    s=report["snapshot"]
    return digest(json.dumps({"eligible":s["eligible"],"player":s["player"],"source":report["source"]},sort_keys=True,separators=(",",":"),ensure_ascii=False).encode())

def merge(old,incoming,catalog,choices=None):
    """Three-way field merge. Missing observations never remove cards or facts."""
    choices={} if choices is None else choices
    if not isinstance(choices,dict) or any(v not in ("local","file") for v in choices.values()):raise InputError("请选择保留手动值或采用文件值")
    rows=[];conflicts=set();added={"members":0,"snaps":0};retained={"members":[],"snaps":[]}
    result=copy.deepcopy(incoming);facts=copy.deepcopy(old["facts"]);current=copy.deepcopy(old["snapshot"])
    def resolve(key,label,before,local,new,manual=None,**meta):
        if new is None:return local,before
        changed_manually=before!=local if manual is None else manual
        conflict=changed_manually and local!=new
        if conflict:conflicts.add(key)
        selected=local if changed_manually and choices.get(key)=="local" else new
        if local!=new or before!=new:
            rows.append({"key":key,"field":label,"before":local,"imported":new,"original":before,
                "conflict":conflict,"selected":selected,**meta})
        return selected,new
    for kind in ("members","snaps"):
        baseline={r["id"]:r for r in old["facts"]["eligible"][kind]}
        live={r["id"]:r for r in old["snapshot"]["eligible"][kind]}
        fresh={r["id"]:r for r in incoming["facts"]["eligible"][kind]}
        base_rows=[];effective=[]
        for identity in sorted(set(live)|set(fresh)):
            card=catalog.cards[kind].get(str(identity),{})
            meta={"kind":kind,"id":identity,"name":card.get("name",f"卡牌 #{identity}"),"character":card.get("character","")}
            if identity not in live:
                added[kind]+=1;base_rows.append(copy.deepcopy(fresh[identity]));effective.append(copy.deepcopy(fresh[identity]))
                rows.append({"key":f"{kind}:{identity}:new","field":"新增成员卡" if kind=="members" else "新增留影",
                    "before":None,"imported":{k:v for k,v in fresh[identity].items() if k!="id"},"conflict":False,**meta})
                continue
            base=copy.deepcopy(baseline.get(identity,live[identity]));value=copy.deepcopy(live[identity])
            if identity not in fresh:retained[kind].append(identity)
            else:
                level_modified=base.get('level')!=value.get('level')
                for field,label in FIELDS.items():
                    if kind=="snaps" and field=="rank":label="留影突破阶段"
                    if field not in value:continue
                    value[field],base[field]=resolve(f"{kind}:{identity}:{field}",label,base.get(field),value.get(field),fresh[identity].get(field),**meta)
                # A raw export's level and experience are one observation. Do not
                # combine a newly projected level with an older acquisition's exp.
                # Explicit manual levels have no corresponding observed exp.
                if fresh[identity].get('level') is not None:
                    base['exp']=fresh[identity].get('exp')
                    manual_kept=level_modified and choices.get(f"{kind}:{identity}:level")=='local'
                    value['exp']=None if manual_kept else fresh[identity].get('exp')
            base_rows.append(base);effective.append(value)
        facts["eligible"][kind]=base_rows;current["eligible"][kind]=effective
        id_key="memberIds" if kind=="members" else "snapIds"
        facts["ownedFacts"][id_key]=[r["id"] for r in base_rows];current["ownedFacts"][id_key]=[r["id"] for r in effective]
    # Account facts have independent coverage: an omitted/unknown value is not zero.
    op=old["facts"]["player"];cp=current["player"];np=incoming["facts"]["player"];bp=facts["player"]
    cp["vipRank"],bp["vipRank"]=resolve("account:tgw","TGW 等级",op["vipRank"],cp["vipRank"],np["vipRank"],kind="account",name="账号养成")
    for group,item in (("characterRanks",False),("bandItemFacts",True)):
        base={r["id"]:r for r in op[group]["values"]};live={r["id"]:r for r in cp[group]["values"]};fresh={r["id"]:r for r in np[group]["values"]}
        merged={};effective={}
        for identity in sorted(set(base)|set(live)|set(fresh)):
            a=base.get(identity);c=live.get(identity);n=fresh.get(identity)
            # The source's stored zero is explicitly ambiguous ownership in our adapter.
            if item and n is not None and (type(n.get("owned"))is not bool or (n["owned"] and n.get("level") is None)):n=None
            label=catalog.items.get(identity,str(identity)) if item else f"角色 {identity} 评级"
            manual=(identity in old['manualItemOverrides']) if item and 'manualItemOverrides' in old else None
            value,original=resolve(f"account:{group}:{identity}","拥有状态及等级" if item else "评级",a,c,n,manual=manual,kind="account",name=label)
            if original is not None:merged[identity]=copy.deepcopy(original)
            if value is not None:effective[identity]=copy.deepcopy(value)
        bp[group]={"coverage":incoming["facts"]["player"][group]["coverage"],"values":list(merged.values())}
        cp[group]={"coverage":"complete" if cp[group]["coverage"]=="complete" or incoming["snapshot"]["player"][group]["coverage"]=="complete" else "partial","values":list(effective.values())}
    catalog.refresh_coverage(bp)
    catalog.refresh_coverage(cp)
    for player,previous in ((bp,op),(cp,old['snapshot']['player'])):
        ranks=player['characterRanks']
        before={r['id']:r['value'] for r in previous['characterRanks']['values']}
        if ranks['coverage']=='complete' or before!={r['id']:r['value'] for r in ranks['values']}:
            player['characterTotalRank']=None
    unknown=set(choices)-conflicts
    if unknown:raise InputError("冲突选项已经变化，请重新预览")
    result["counts"]={k:len(current["eligible"][k]) for k in ("members","snaps")}
    revision=incoming["source"]["sha256"]+":file-update:"+uuid.uuid4().hex
    facts["revision"]=incoming["source"]["sha256"];current["revision"]=revision
    facts["datasetId"]=catalog.data_sha;current["datasetId"]=catalog.data_sha
    result["facts"]=facts;result["snapshot"]=current
    if 'manualItemOverrides' in old:
        latest={r['id']:r for r in facts['player']['bandItemFacts']['values']}
        result['manualItemOverrides']=sorted(r['id'] for r in current['player']['bandItemFacts']['values']
            if r['id'] in old['manualItemOverrides'] and r!=latest.get(r['id']))
    result.pop("manualCultivation",None)
    result["fileUpdateLineage"]={"previousSource":old["source"]["sha256"],"importedSource":incoming["source"]["sha256"],
        "policy":"retain-unobserved-three-way/1","retainedIds":retained}
    if old.get("manualFacts"):result["retainedManualFacts"]=copy.deepcopy(old["manualFacts"])
    return result,{"rows":rows,"added":added,"retained":{k:len(v) for k,v in retained.items()},"conflicts":len(conflicts),
        "fileCounts":incoming["counts"],"resultCounts":result["counts"]}

class LibraryUpdates:
    def __init__(self,app):self.app=app;self.pending=None
    def update(self,value,*,cancel=None,rematch=False):
        """One explicit update action, atomically saved without confirmation UI.

        User policy supersedes the previous mandatory preview/reconciliation UX;
        legacy research preview endpoints remain read-only.
        """
        self.pending=None
        text=value.get('text')
        if not isinstance(text,str) or len(text.encode())>16*1024**2:raise InputError('请选择不超过 16 MiB 的卡库 JSON')
        name=value.get('name','本次卡库更新')
        if not isinstance(name,str) or len(name)>200:raise InputError('文件名过长或无效')
        doc=json.loads(text.lstrip('\ufeff'),object_pairs_hook=_pairs)
        skipped=[]
        if isinstance(doc,dict) and doc.get('format')=='ournotes-growth-snapshot':
            from local_app.raw_growth import automatic
            incoming,skipped=automatic(self.app,text.encode(),rematch=rematch)
            if rematch:
                # An archived read can only supply the previously skipped observations.
                pending={(r['kind'],r['id']) for r in self.app.report['rawImport']['skipped']}
                for kind,rows in incoming['facts']['eligible'].items():
                    owned={r['id'] for r in self.app.report['snapshot']['eligible'][kind]}
                    incoming['facts']['eligible'][kind]=[r for r in rows if (kind,r['id']) in pending and r['id'] not in owned]
                skipped[:]=[r for r in skipped if (r['kind'],r['id']) in pending]
                player=incoming['facts']['player']
                player['vipRank']=None
                for group,kind in (('characterRanks','characterRanks'),('bandItemFacts','bandItems')):
                    rows=player[group]['values']
                    existing={r['id'] for r in self.app.report['snapshot']['player'][group]['values']}
                    player[group]['values']=[r for r in rows if (kind,r['id']) in pending and r['id'] not in existing]
            p=self._stage(incoming,text.encode(),name)
            if rematch:self.pending['rematch']=True
        else:p=self.preview(value)
        try:
            if cancel is not None and cancel():raise InputError('本次更新已停止，卡库没有改变')
            first_read=(doc.get('format')=='ournotes-growth-snapshot' and not self.app.validation['ready']
                        and not any(self.app.report['counts'].values()) and not p['validation']['errors'])
            if not p['ready'] and not first_read:raise InputError(validation_problem(p['validation'],self.app.catalog))
            # Selection of this file / the requested native read is the user's
            # update action. This does not assert a verified account identity.
            candidate,_=merge(self.app.report,self.pending['incoming'],self.app.catalog)
            resolved=rematch and len(skipped)<len(self.app.report['rawImport']['skipped'])
            if not resolved and fingerprint(candidate)==fingerprint(self.app.report):
                result={'account':self.app.account()}
                message='卡库已经是最新。'
            else:
                result=self.commit({'id':p['id'],'sameAccount':True,'choices':{}},cancel=cancel,first_read=first_read)
                message='卡库已自动更新，可撤销本次更新。' if p['ready'] else '已读取卡库。请在修改养成中补齐缺失的账号加成后配队。'
            note=f'有 {len(skipped)} 项养成已保留原始记录，等待资料更新后重新匹配。' if skipped else ''
            return {**result,'updated':True,'changes':{k:p[k] for k in ('added','conflicts','rows','retained')},
                'skipped':skipped,'message':message+note}
        finally:self.pending=None
    def preview(self,value):
        self.pending=None
        text=value.get('text')
        if not isinstance(text,str) or len(text.encode())>16*1024**2:raise InputError('请选择不超过 16 MiB 的 JSON 文件')
        document=json.loads(text.lstrip('\ufeff'),object_pairs_hook=_pairs)
        name=value.get("name","选择的卡库.json")
        if not isinstance(name,str) or len(name)>200:raise InputError("文件名过长")
        if isinstance(document,dict) and document.get('format')=='ournotes-growth-snapshot':
            from local_app.raw_growth import prepare
            raw=text.encode();incoming,records=prepare(self.app,raw)
            view=self._stage(incoming,raw,name,preview_only=True)
            self.pending['reviewRecords']=records
            return dict(view,rawReview={'records':records,'checks':incoming['rawImport']['checks'],
                'sourceVerified':False,'mode':'needs-game-ui-review'},
                problem='文件来源版本尚未验证。不能直接应用；请只选择已经在游戏中核对的实际变化，再生成确认预览。')
        raw=read_profile(text)
        catalog=self.app.catalog
        try:incoming,_=catalog.prepare(raw,False)
        except InputError as error:
            if "版本" in str(error):raise InputError("这份文件的游戏版本尚未支持，请保留当前卡库，等待资料更新后再试。") from None
            raise InputError("文件中的养成字段暂不支持或存在缺失，请在 OtoNote 核对并导出个人养成备份后重试。当前卡库不会改变。") from None
        return self._stage(incoming,raw,name)

    def review_raw(self,value):
        p=self.check(value)
        if not self.app.experimental or 'reviewRecords' not in p:raise InputError('没有待核对的原始导出')
        if value.get('sameAccount')is not True:raise InputError('请确认这份导出属于当前卡库对应的账号')
        from local_app.raw_growth import reviewed
        incoming=reviewed(self.app,p,value.get('reviews'))
        view=self._stage(incoming,p['raw'],p['name'])
        self.pending['requiresManualReconciliation']=True
        return dict(view,manualReconciled=True,notice='仅更新你逐项核对的实际养成；导出来源仍未被自动认证。未选择的记录保留本机现值。')

    def preview_snapshot(self,incoming,cancel=None):
        if incoming.get('format')!='ournotes-research.sync-preview/1' or incoming.get('calculationEligible')is not False:
            raise InputError('只接受离线、未绑定的研究快照')
        return self._stage(incoming,None,'离线同步观察（未验证）',preview_only=True,cancel=cancel)

    def _stage(self,incoming,raw,name,preview_only=False,cancel=None):
        catalog=self.app.catalog
        result,view=merge(self.app.report,incoming,catalog)
        # Validation is serialized with searches, edits and dataset activation.
        numerical=copy.deepcopy(result)
        if preview_only:
            numerical['snapshot']['format']='ournotes.owned-snapshot/1';numerical['snapshot']['datasetId']=catalog.data_sha
        validation=self.app.validate(numerical) if cancel is None else self.app.validate(numerical,cancel=cancel)
        if cancel is not None and cancel.is_set():raise InputError('同步已取消，未产生可应用快照')
        pending={"id":uuid.uuid4().hex,"raw":raw,"incoming":incoming,"name":name,
            "baseRevision":self.app.report["snapshot"]["revision"],"datasetId":catalog.data_sha,'canCommit':not preview_only}
        self.pending=pending
        return {"id":pending["id"],"name":name,**view,"ready":validation["ready"],'canCommit':not preview_only,'validation':validation,
            "notice":"只更新文件中明确记录的养成；没有列出的旧卡保留。新数据会覆盖对应的手动修改。",
            "problem":None if validation["ready"] else "合并后仍有缺失或不合规养成，请核对文件或冲突选择；确认前不会修改卡库。"}
    def check(self,value):
        p=self.pending
        if not p or value.get("id")!=p["id"] or p["baseRevision"]!=self.app.report["snapshot"]["revision"] or p["datasetId"]!=self.app.catalog.data_sha:
            raise InputError("卡库或游戏资料已经变化，请重新选择文件并预览")
        return p
    def commit(self,value,*,cancel=None,first_read=False):
        p=self.check(value)
        if not p.get('canCommit',True):raise InputError('同步来源证据未验证，只能预览；原始卡库和手动修订不会改变')
        if p.get('requiresManualReconciliation') and (not self.app.experimental or value.get('manualReconciled')is not True):
            raise InputError('请确认正在将已核对的实际养成保存到实验版副本')
        if value.get("sameAccount")is not True:raise InputError("请先确认这份文件属于当前卡库对应的游戏账号")
        result,view=merge(self.app.report,p["incoming"],self.app.catalog,value.get("choices",{}))
        validation=self.app.validate(result)
        if not validation["ready"] and (not first_read or validation["errors"]):raise InputError("合并后的养成还不能用于配队，请检查缺失信息及冲突选择；原卡库未改变")
        if cancel is not None and cancel():raise InputError('本次更新已停止，卡库没有改变')
        if self.app.closing:raise InputError("程序正在关闭，本次更新未保存")
        key=uuid.uuid4().hex
        before=copy.deepcopy(self.app.journal.data)
        history_raw=json.dumps(before,ensure_ascii=False,separators=(",",":")).encode()
        # Immutable source bytes and the previous complete journal, not credentials.
        self.save_private("imports",p["incoming"]["source"]["sha256"],p["raw"])
        self.save_private("library-update-history",key,history_raw)
        journal=create(result)
        journal["history"]=copy.deepcopy(before["history"][-4998:])+[{"id":key,"operation":"fileUpdate","at":datetime.now(timezone.utc).isoformat(),"changes":[]}]
        journal["fileUpdateUndo"]={"key":key,"sha256":digest(history_raw),"appliedFingerprint":fingerprint(result)}
        if p.get('rematch'):journal['fileUpdateUndo']['rematch']=True
        self.app.journal.commit(journal,self.app.report_path)
        self.app.report=result;self.app.validation=validation;self.app.invalidate();self.pending=None
        return {"account":self.app.account(),"message":"卡库已更新，未提供的养成已保留，可撤销本次更新。"}
    def save_private(self,folder,key,raw):
        root=self.app.directory/folder;root.mkdir(exist_ok=True)
        if root.is_symlink() or getattr(root.lstat(),"st_file_attributes",0)&0x400:raise InputError("本机备份目录无效，请检查保存位置")
        files=list(root.glob("*.json"))
        if len(files)>=100 or sum(f.stat().st_size for f in files)+len(raw)>64*1024**2:
            raise InputError("本机更新备份已达上限，请先备份并整理后再更新")
        path=root/(key+".json")
        if path.exists():
            if path.is_symlink() or path.read_bytes()!=raw:raise InputError("已有备份校验失败，未覆盖")
        else:
            with path.open("xb") as stream:stream.write(raw)
    def undo(self,value):
        if value.get("baseRevision")!=self.app.report["snapshot"]["revision"]:raise InputError("卡库已变化，请刷新后重试")
        entry=self.app.journal.data.get("fileUpdateUndo")
        if not entry:raise InputError("没有可撤销的卡库更新")
        if fingerprint(self.app.report)!=entry["appliedFingerprint"]:raise InputError("更新后还有养成修改，请先撤销这些修改，再撤销卡库更新")
        key=entry["key"]
        if not isinstance(key,str) or len(key)!=32 or any(c not in "0123456789abcdef" for c in key):raise InputError("更新备份无效，未修改当前卡库")
        path=self.app.directory/"library-update-history"/(key+".json")
        if path.is_symlink() or path.stat().st_size>24*1024**2:raise InputError("更新备份无效")
        raw=path.read_bytes()
        if digest(raw)!=entry["sha256"]:raise InputError("更新备份校验失败，当前卡库已保留")
        journal=json.loads(raw);report=copy.deepcopy(journal["currentReport"])
        if report["snapshot"]["datasetId"]!=self.app.catalog.data_sha:report=self.app.catalog.rebind(report)
        validation=self.app.validate(report)
        if not validation["ready"]:raise InputError("旧版卡库暂未通过检查，当前卡库已保留")
        if entry.get('rematch'):journal['rematchDeclined']=True
        journal["currentReport"]=report
        self.app.journal.commit(journal,self.app.report_path)
        self.app.report=report;self.app.validation=validation;self.app.invalidate();self.pending=None
        return {"account":self.app.account(),"message":"已恢复本次更新前的卡库和手动修改。"}

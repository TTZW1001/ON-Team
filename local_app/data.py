"""Reviewed public dataset and lossless account import boundary."""
from __future__ import annotations
import hashlib
import json
import os
import re
from pathlib import Path
from adapters.otonote import InputError, _pairs, bind, convert
from local_app.compatibility import validate_dataset, check_metadata
from local_app.timeline import verify_event
from local_app.media import reference

ROOT=Path(__file__).resolve().parents[1]
P1=Path(os.environ.get("OURNOTES_BASELINE",str(ROOT/"build/baseline")))
DATA=P1/"public/deck-data.json"
DATA_SHA="4c93af2bda304b2c9a6282f61703552c6cb4367655396542e8ce960bdd1ac643"
MODEL_SHA="b66fb115dbd7e363a1a9e73a02a41a9dc26b246a576c2efef65d7002cad9e23a"

def export_master(release):
    # OtoNote's release envelope identifies the region and an immutable Master.
    match=re.fullmatch(r'global-prod-remote-[a-z0-9-]{1,100}-([a-f0-9]{32})-[a-f0-9]{13}',release)
    return match[1] if match else None

def digest(raw): return hashlib.sha256(raw).hexdigest()
def text(value):
    if isinstance(value,list): return next((value[i] for i in [3,2,0,1] if i<len(value) and value[i]),"")
    return value if isinstance(value,str) else ""

def song_names(titles, music_id):
    """Haneoka locale order matches the game's Japanese, English, TW, CN, Korean."""
    original = text(titles[0]) if titles else ''
    for title in titles[2:4]:
        if isinstance(title, str) and re.search(r'[\u3400-\u4dbf\u4e00-\u9fff]', title) and not re.search(r'[ぁ-ゖァ-ヺｦ-ﾝ]', title):
            return title, original
    return original or f'歌曲 #{music_id}', original

def display_metadata(raw,identity,expected):
    if len(raw)>12*1024**2 or digest(raw)!=expected:raise ValueError("名称资料摘要不符")
    meta=json.loads(raw)
    if not isinstance(meta,dict) or not isinstance(identity,dict) or meta.get('identity')!=identity or not re.fullmatch(r'r-[0-9a-f]{20}',str(identity.get('releaseId'))) or not identity.get('sourceId'):
        raise ValueError("名称资料发布身份不一致")
    check_metadata(meta)
    # Never apply another release's arena rules to the baseline deck.
    meta.pop('arena',None)
    return meta

class Catalog:
    def __init__(self,bundle=None):
        self.path=DATA if bundle is None else Path(bundle)/"deck-data.json"
        self.raw=self.path.read_bytes()
        self.data_sha=digest(self.raw)
        baseline_raw=DATA.read_bytes()
        if digest(baseline_raw)!=DATA_SHA:raise ValueError("P1 兼容性基线损坏，请恢复原已审核数据")
        baseline=json.loads(baseline_raw)
        self.data=json.loads(self.raw)
        self.isolated_rules={}
        self.compatibility=validate_dataset(self.data,baseline,allow_isolation=True,isolated=self.isolated_rules)
        self.manifest=None
        if bundle is not None:
            self.manifest=json.loads((Path(bundle)/"bundle.json").read_bytes())
            if self.manifest.get("format")!="ournotes-local.dataset-bundle/1" or self.manifest["dataSha256"]!=self.data_sha:
                raise ValueError("更新包清单与数据不符")
            producer=self.manifest.get('producer')
            if producer in ('ournotes-public-projection/1','ournotes-public-git-projection/1'):
                proof_raw=(Path(bundle)/'public-build.json').read_bytes()
                proof=json.loads(proof_raw);p=self.data['provenance'];projection=p.get('publicProjection',{})
                if (digest(proof_raw)!=self.manifest.get('publicBuildSha256') or proof.get('format')!=producer
                    or projection.get('format')!=proof['format'] or projection.get('masterCommit')!=proof.get('masterCommit')
                    or projection.get('manifestSha256')!=proof.get('manifestSha256')
                    or proof.get('masterVersion')!=p['master']['version'] or proof['masterVersion']!=self.manifest['masterVersion']
                    or proof.get('resourceVersion')!=p['catalog']['resourceVersion'] or proof['resourceVersion']!=self.manifest['resourceVersion']
                    or proof.get('client')!=p['client'] or proof.get('charts')!=len(self.data['charts'])):
                    raise ValueError('本机转换资料的版本凭证不完整，已保留旧资料')
                if producer=='ournotes-public-projection/1':
                    client=json.loads((Path(bundle)/'game-client-manifest.json').read_bytes())
                    hashes={r['file'].removesuffix('.bin'):r['sha256'] for r in client['master']['tables']}
                    if (client.get('server')!='intl' or client.get('sourceId')!=self.manifest['identity']['sourceId']
                        or client['master']['systemVersion']!=proof['masterVersion'] or client['addressables']['catalogHash']!=proof['resourceVersion']
                        or any(hashes.get(k)!=v['sha256'] for k,v in p['master']['tables'].items())):
                        raise ValueError('本机转换资料与公开发布身份不匹配')
                else:
                    master_raw=(Path(bundle)/'public-master-manifest.json').read_bytes()
                    master_manifest=json.loads(master_raw)
                    hashes={r['name'].removesuffix('.bin'):r['hash'] for r in master_manifest['files']}
                    if (digest(master_raw)!=proof['manifestSha256'] or master_manifest['version']!=proof['masterVersion']
                        or not re.fullmatch('[a-f0-9]{40}',proof['masterCommit'])
                        or p['catalog']['resourceVersion']!=self.manifest['identity']['sourceId']
                        or projection.get('haneokaIdentity')!=self.manifest['identity']
                        or any(hashes.get(k)!=v['sha256'] for k,v in p['master']['tables'].items())):
                        raise ValueError('公开版本凭证与卡牌资料不匹配')
        elif self.data_sha!=DATA_SHA:raise ValueError("初始资料版本不匹配")
        self.tables={name:[dict(zip(table["columns"],row)) for row in table["rows"]]
                     for name,table in self.data["master"].items()}
        self._edit_rules={}
        path=P1/"public/team-builder.json" if bundle is None else Path(bundle)/"metadata.json"
        if bundle is None and not path.exists():
            meta={}
            self.metadata_sha=None
            try:
                receipt=json.loads((P1/'public/display-receipt.json').read_bytes())
                raw=(P1/'public/display.json').read_bytes()
                meta=display_metadata(raw,receipt['identity'],receipt['sha256'])
                self.metadata_sha=receipt['sha256']
            except (OSError,ValueError,KeyError,TypeError):
                pass  # Display-only cache. Master IDs remain available without names.
        else:
            metadata_raw=path.read_bytes()
            expected="014f3666eb3ff124687a0b8fbf07e1037d3f47e0f6c48a39fe797cadcc5ede0f" if bundle is None else self.manifest["metadataSha256"]
            if digest(metadata_raw)!=expected:raise ValueError("名称资料摘要不符，请恢复 P1 已审核元数据")
            self.metadata_sha=expected
            meta=json.loads(metadata_raw)
            check_metadata(meta)
        self.identity=meta.get("identity",{})
        self.media={}
        if self.manifest is not None and self.manifest["identity"]!=self.identity:raise ValueError("元数据发布身份不一致")
        self.playable={r['_id'] for r in self.tables['MasterCharacter'] if r['_isNonPlayable'] is False}
        for key in ('bands','bandItems','characters','songs','events','members','snapshots'):
            meta.setdefault(key,{})
        self.metadata=meta
        self.bands=[{'id':r['_id'],'name':text(meta['bands'].get(str(r['_id']),{}).get('bandName')) or f"乐队 #{r['_id']}"}
                    for r in self.tables['MasterBand']]
        self.item_ids={r['_id'] for r in self.tables['MasterBandItem']}
        self.items={identity:text(meta['bandItems'].get(str(identity),{}).get('name')) or f'乐器 #{identity}'
                    for identity in self.item_ids}
        chart_ids={c['scoreId'] for c in self.data['charts']}
        score_rows={r['_id']:r for r in self.tables['MasterLiveMusicScore']}
        rank_groups={r['_group'] for r in self.tables['MasterLiveScoreRank']}
        omitted_songs=0
        self.songs=[]
        for row in self.tables['MasterLiveMusic']:
            identity=row['_id']
            value=meta['songs'].setdefault(str(identity),{})
            difficulties=[{'scoreId':row[field],'name':name,'level':score_rows[row[field]]['_musicScoreLevel']}
                          for field,name in [('_easyID','EASY'),('_normalID','NORMAL'),('_hardID','HARD'),('_expertID','EXPERT')]
                          if row[field] in chart_ids and row[field] in score_rows]
            titles=value.get('musicTitle') or []
            name,original=song_names(titles,identity)
            if difficulties and row['_liveScoreRankGroup'] in rank_groups:
                self.songs.append({'id':identity,'name':name,'originalTitle':original,
                    'titles':[v for v in titles if isinstance(v,str) and v],
                    'bandIds':value.get('bandIds', [value['bandId']] if 'bandId' in value else []),
                    'bandName':text(value.get('bandName')),'difficulties':difficulties,
                    'phonetics':[],'aliasSource':'Haneoka 公开多语言名称' if titles else None,
                    'thumbnail':self.thumbnail(value.get('jacketThumbUrl'))})
            else:omitted_songs+=1
        self.songs.sort(key=lambda s:s['id'])
        # Some published song credits (e.g. CRYCHIC) are not playable MasterBand rows.
        # Add a filter only when the source gives a single unambiguous name for that ID.
        known_bands={b["id"] for b in self.bands}
        other={i for s in self.songs for i in s["bandIds"]}-known_bands
        for i in sorted(other):
            names={s["bandName"] for s in self.songs if s["bandIds"]==[i]}
            if len(names)==1:self.bands.append({"id":i,"name":next(iter(names))})
        self.events=[]
        grades={r['_liveScoreRank'] for r in self.tables['MasterLiveScoreRank']}
        def complete_rewards(rows):
            return bool(grades) and len(rows)==len(grades) and {r['_scoreRank'] for r in rows}==grades
        def supports_items(event,challenge):
            prefix='ChallengeLive' if challenge else 'Live'
            group=event['_challengeLiveEventRewardGroup' if challenge else '_liveEventRewardGroup']
            rows=[r for r in self.tables['Master'+prefix+'EventReward'] if r['_eventGroup']==group]
            return group>0 and complete_rewards(rows) and all(
                r['_probability']==10000 and r['_resourceType']==1 and r['_resourceId']==event['_eventItemId']>0
                and r['_resourceCount']>=0 for r in rows)
        cp_rows=self.tables['MasterLiveChallengePoint']
        cp_supported=complete_rewards(cp_rows) and all(r['_value']>=0 for r in cp_rows)
        live_point_groups={row['_group'] for row in self.tables['MasterLiveEventPoint']}
        for r in self.tables["MasterEvent"]:
            v=meta["events"].get(str(r["_id"]),{})
            self.events.append({"id":r["_id"],"name":text(v.get("title")) or r["_nameTextId"],
                "eventType":r["_eventType"],
                "freeItems":supports_items(r,False),"challengeItems":supports_items(r,True),
                "earnChallengePt":r["_eventType"]==1 and cp_supported,
                "supported":r["_eventType"] in (1,2) and r["_liveEventPointGroup"] in live_point_groups,**verify_event(r)})
        self.boost_counts={0}|{r["_consumedLiveBoostCount"] for r in self.tables["MasterLiveMusicBoostBonus"]}
        self.boosts=[] # filled from the native engine, including the native zero-consumption case
        self.challenge_counts={r["_consumedChallengePointCount"] for r in self.tables["MasterChallengeMusicBoostBonus"]}
        self.challenge_options=[] # multipliers come exclusively from the native engine
        songs_by_id={s["id"]:s for s in self.songs}
        for e in self.events:
            row=next(r for r in self.tables["MasterEvent"] if r["_id"]==e["id"])
            published=[r for r in self.tables["MasterChallengeMusic"] if r["_eventId"]==e["id"]]
            choices=[r for r in published if r["_liveMusicId"] in songs_by_id and
                     all(r.get(k) in (None,"","null") for k in ("_stratAt","_endAt"))]
            reason=""
            if row["_eventType"]!=1:reason="此活动类型暂不支持挑战演出"
            elif not choices:reason="此活动暂无资料齐全的挑战歌曲"
            elif not any(r["_group"]==row["_challengeLiveEventPointGroup"] for r in self.tables["MasterChallengeLiveEventPoint"]):reason="此活动的挑战奖励规则缺失"
            elif not self.challenge_counts or any(type(n)is not int or n<=0 for n in self.challenge_counts):reason="挑战 PT 消耗规则缺失或无效"
            e.update(challengeSupported=not reason,challengeReason=reason,challengeSongs=[{"challengeMusicId":r["_id"],"musicId":r["_liveMusicId"]} for r in choices],
                     challengeUnavailable=len(published)-len(choices))
        trial_music=self.data['provenance'].get('trialMusic',[])
        for e in self.events:
            published=[r for r in trial_music if r['eventId']==e['id']]
            choices=[r for r in published if r['liveMusicId'] in songs_by_id and r['musicType'] in (1,2,3,4,5,99) and r['startAt']==r['endAt']==0]
            e.update(trialSupported=e['eventType']==2 and bool(choices),
                     trialSongs=[{'trialMusicId':r['id'],'musicId':r['liveMusicId']} for r in choices],
                     trialUnavailable=len(published)-len(choices))
        self.cards={}
        skill_tables={kind:{r['_id']:r['_gekisouMissionType'] for r in self.tables[table]}
            for kind,table in [('members','MasterGekisouSkill'),('snaps','MasterGekisouSupportSkill')]}
        for kind,table,key in [("members","MasterMemberCard","members"),("snaps","MasterSupportCard","snapshots")]:
            self.cards[kind]={}
            for r in self.tables[table]:
                v=meta[key].get(str(r["_id"]),{})
                cid=r.get("_characterID")
                self.cards[kind][str(r["_id"]) ]={"id":r["_id"],"name":text(v.get("name")) or f'卡片 {r["_id"]}',
                    "character":text(meta["characters"].get(str(cid),{}).get("characterName")) or "", "rarity":r["_rarity"],
                    "thumbnail":self.thumbnail(v.get("image")),
                    'gekisouSkills':[{'id':i,'mission':skill_tables[kind].get(i)} for i in
                        ([r['_gekisouSkillID']] if kind=='members' else [r['_gekisouSupportSkillId01'],r['_gekisouSupportSkillId02']]) if i]}
        self.sources={"server":"global-hmt / tw","datasetId":self.data_sha,"modelSha256":MODEL_SHA,
            "masterVersion":self.data["provenance"]["master"]["version"],"resourceVersion":self.data["provenance"]["catalog"].get("resourceVersion") if self.manifest is None else self.manifest["resourceVersion"],
            "clientVersion":self.data['provenance']['client']['versionName'],"simCommit":"79323938022a1a586e259376de5fb60c6c688c8b",
            "links":[{"name":"Master 数据来源","url":"https://github.com/StarMoe-org/moenotes-masterdata/tree/4527835bfb95f9d2db8c12690e53d425ce10d519/hk-tw-mo"},
                     {"name":"公开 runtime 数据流程","url":"https://github.com/StarMoe-org/moenotes/blob/63459d8f42170c514ed01f64ebab70e10f03a7c8/src/lib/deck/runtime-source.ts"},
                     {"name":"Haneoka 数据使用说明","url":"https://docs.haneoka.org/getting-started/introduction/"},
                     {"name":"ournotes-deck 计算核心","url":"https://github.com/empty-sekai/ournotes-deck"}],
            "licenseNote":"上游代码保留 MIT/Apache-2.0 等各自许可；游戏内容权利归原权利方。公开游戏数据仅本机缓存，再分发范围未确认，源码不包含游戏数据或图片。"}
        self.sources["haneokaIdentity"]=self.identity
        self.compatibility["missingCharts"]=len(self.data["provenance"].get("publicProjection",{}).get("missingScoreIds",[]))
        self.compatibility["omittedSongs"]=omitted_songs
        self.sources["compatibility"]=self.compatibility
        if self.manifest:
            self.sources["links"][0]={"name":"当前公开数据构建来源","url":"https://storage.bdon.moe/moenotes/music-data/build.json"}
            if self.manifest.get('producer') in ('ournotes-public-projection/1','ournotes-public-git-projection/1'):
                self.sources['links'][0]={'name':'当前公开资料固定版本','url':'https://github.com/StarMoe-org/moenotes-masterdata/tree/'+self.data['provenance']['publicProjection']['masterCommit']+'/hk-tw-mo'}
            self.sources["receipts"]=self.manifest["receipts"]
        self.enrich_phonetics()

    def thumbnail(self,path):
        value=reference(path,self.identity)
        if value is None:return None
        self.media[value["key"]]=value
        return "/api/images/"+value["key"]

    def edit_rules(self,kind,identity):
        key=(kind,identity)
        if key not in self._edit_rules:self._edit_rules[key]=self._read_edit_rules(kind,identity)
        return self._edit_rules[key]

    def _read_edit_rules(self,kind,identity):
        table="MasterMemberCard" if kind=="members" else "MasterSupportCard"
        row=next((r for r in self.tables[table] if r["_id"]==identity),None)
        if row is None:raise InputError("卡牌不在真实 Master 中")
        if kind=="members":
            return {"levels":sorted({r["_level"] for r in self.tables["MasterMemberCardLevel"] if r["_group"]==row["_memberCardLevelGroup"]}),
                "ranks":sorted({r["_rank"] for r in self.tables["MasterMemberCardRank"] if r["_group"]==row["_memberCardRankGroup"]}),
                "awake":sorted({r["_awakeCount"] for r in self.tables["MasterMemberCardAwake"] if r["_group"]==row["_memberCardAwakeGroup"]}),
                "caps":{r["_awakeCount"]:r["_limitLevel"] for r in self.tables["MasterMemberCardLevelLimit"] if r["_rarity"]==row["_rarity"]},
                "liveSkillLevel":sorted({r["_level"] for r in self.tables["MasterLiveSkillEffect"]
                    if r["_liveSkillID"]==row["_liveSkillID"] and type(r["_level"]) is int and r["_level"]>0}),
                "gekisouSkillLevel":sorted({r["_level"] for r in self.tables["MasterGekisouSkillEffect"]
                    if r["_gekisouSkillID"]==row["_gekisouSkillID"] and type(r["_level"]) is int and r["_level"]>0})}
        ranks=[r for r in self.tables["MasterSupportCardRank"] if r["_group"]==row["_supportCardRankGroup"]]
        return {"levels":sorted({r["_level"] for r in self.tables["MasterSupportCardLevel"] if r["_group"]==row["_supportCardLevelGroup"]}),
            "ranks":sorted(r["_rank"] for r in ranks),"caps":{r["_rank"]:r["_limitLevel"] for r in ranks},
            "derivedSkills":{r["_rank"]:{"normal":[{"id":row[f"_supportSkillId0{i}"],"level":r[f"_supportSkill0{i}Level"]} for i in (1,2) if row[f"_supportSkillId0{i}"]!=0],
                "gekisou":[{"id":row[f"_gekisouSupportSkillId0{i}"],"level":r[f"_gekisouSupportSkill0{i}Level"]} for i in (1,2) if row[f"_gekisouSupportSkillId0{i}"]!=0]} for r in ranks}}

    def instrument_levels(self,identity):
        recorded={r['_level'] for r in self.tables['MasterBandItemLevel'] if r['_bandItemId']==identity and r['_level']>0}
        effects={r['_level'] for r in self.tables['MasterBandItemSkillEffect'] if r['_bandItemId']==identity}
        return sorted(recorded & effects)

    def character_rank_values(self):
        return sorted({r['_rank'] for r in self.tables['MasterCharacterRank'] if r['_rank']>0})

    def tgw_levels(self):
        return sorted({r['_vipRank'] for r in self.tables['MasterVip'] if r['_vipRank']>0})

    def character_name(self,identity):
        return text(self.metadata['characters'].get(str(identity),{}).get('characterName')) or f'角色 #{identity}'

    def refresh_coverage(self,player):
        ranks=player['characterRanks']
        ranks['coverage']='complete' if self.playable<={r['id'] for r in ranks['values']} else 'partial'
        items=player['bandItemFacts']
        items['coverage']='complete' if self.item_ids<={r['id'] for r in items['values'] if type(r['owned']) is bool} else 'partial'

    def validate_edits(self,report,changes):
        player=report['snapshot']['player']
        for change in changes:
            kind,identity=change["kind"],change["id"]
            if kind=='characterRanks':
                if identity not in self.playable or change['fields']['value'] not in self.character_rank_values():
                    raise InputError('角色或评级不在当前游戏资料的允许范围内')
                continue
            if kind=='tgw':
                if change['fields']['value'] not in self.tgw_levels():raise InputError('TGW 等级不在当前游戏资料的允许范围内')
                continue
            if kind=='bandItems':
                if identity not in self.item_ids:raise InputError('乐器不在已校验资料中')
                row=next(r for r in player['bandItemFacts']['values'] if r['id']==identity)
                if row['owned'] is True and row['level'] not in self.instrument_levels(identity):raise InputError('乐器等级超出当前游戏规则范围')
                continue
            rules=self.edit_rules(kind,identity)
            row=next(r for r in report["snapshot"]["eligible"][kind] if r["id"]==identity)
            for field,value in change["fields"].items():
                choices=rules.get({"rank":"ranks","level":"levels"}.get(field,field),[])
                if value not in choices:raise InputError(f"卡牌 #{identity} 的{field}不在当前真实规则允许范围内")
            cap=rules["caps"].get(row["awake"] if kind=="members" else row["rank"])
            if cap is None or row["level"] is None or row["level"]>cap:raise InputError(f"卡牌 #{identity} 的等级超过所选阶段上限，请一起调整等级和阶段")

    def enrich_phonetics(self):
        # Historical published readings stay attributed to that immutable release; never infer kanji readings.
        path=P1/"master-source/hk-tw-mo/MasterText.json"
        if not path.is_file():return
        raw=path.read_bytes()
        # P1 pinned checkout bytes (including its reviewed Windows CRLF line endings).
        if digest(raw) not in {"92a82b3983b80156a760b5bca1c34d105a47d05986306a3d54b4f1fd00fc104a",
                              "1b1e9cae276c2df645dbe703611e70e0f58122d291c40aab67a31d3f53a3f3fb"}:return
        texts={r["_id"]:r for r in json.loads(raw)["_allData"]}
        for song in self.songs:
            name=texts.get(f"Music_Tilte_{song['id']}",{}).get("_japanese")
            if name not in song["titles"]:continue
            phonetic=texts.get(f"Music_Phonetic_Tilte_{song['id']}",{})
            song["phonetics"]=[v for k,v in phonetic.items() if k!="_id" and isinstance(v,str) and v and not v.startswith("Music_")]
            song["aliasSource"]+="；读音来自 P1 固定发布 MasterText，罗马音由公开假名机械转写"

    def prepare(self,raw:bytes,confirm_unowned=False):
        if len(raw)>16*1024*1024:raise InputError("卡库文件超过 16 MiB")
        profile=json.loads(raw.decode("utf-8-sig"),object_pairs_hook=_pairs,
                           parse_constant=lambda _:(_ for _ in ()).throw(InputError("无效 JSON 数值")))
        report=convert(profile,raw)
        release=report["source"]["sourceReleaseId"]
        version=self.data["provenance"]["master"]["version"]
        # The original P1 public bundle and its independently reconciled OtoNote
        # export used different Master identifiers for equivalent growth tables.
        accepted={version}
        if self.data_sha==DATA_SHA:accepted.add('0303e2c3c892c2f3ff99fca10bcce661')
        if export_master(release) not in accepted:
            raise InputError("卡库版本与当前已审核数据不一致，请先取得匹配版本资料")
        report=bind(report,self.data,self.raw,{"serverId":"global-hmt","sourceReleaseId":release,
            "deckDataSha256":self.data_sha,"nnnotesRegion":"tw","reviewNote":"P3 version binding validated by model/schema/rule compatibility gate"})
        s=report["snapshot"];p=s["player"]
        ranks={v["id"] for v in p["characterRanks"]["values"]}
        if self.playable<=ranks:p["characterRanks"]["coverage"]="complete"
        recorded={v["id"] for v in p["bandItemFacts"]["values"]}
        absent=sorted(self.item_ids-recorded)
        # P1's explicit user statement is reusable only for its exact source bytes.
        manual_path=P1/"local/manual-facts.json"
        manual=json.loads(manual_path.read_bytes()) if manual_path.is_file() else {}
        reuse=(manual.get("accountSourceSha256")==digest(raw) and set(manual["bandItemsUnowned"])==set(absent))
        if reuse or confirm_unowned is True:
            p["bandItemFacts"]["values"].extend({"id":i,"owned":False,"level":None} for i in absent)
            report["manualFacts"]={"source":"P1 exact-source confirmation" if reuse else "explicit local import checkbox",
                                   "sourceSha256":digest(raw),"bandItemsUnowned":absent}
        if not absent or reuse or confirm_unowned is True:p["bandItemFacts"]["coverage"]="complete"
        report["extensionFormat"]="ournotes-team-up.cultivation-overrides/1 (reserved; no overrides applied)"
        return report,[{"id":i,"name":self.items.get(i,str(i))} for i in absent] if absent and not(reuse or confirm_unowned is True) else []

    def normalize(self,v,clock=None):
        if not isinstance(v,dict):raise InputError("计算条件格式无效")
        if 'compareSongs' in v and type(v['compareSongs'])is not bool:raise InputError('歌曲比较选项无效')
        if 'difficulty' in v and v['difficulty'] not in ('EASY','NORMAL','HARD','EXPERT'):raise InputError('难度选项无效')
        if v.get('compareSongs') is True:
            from local_app.song_comparison import normalize
            return normalize(self,v,clock)
        v={k:x for k,x in v.items() if k not in ('difficulty','compareSongs')}
        if set(v)-{"goal","musicId","scoreId","eventId","budgetMs","boost","mode","challengeMusicId","challengeConsumption","trialMusicId","arenaLeagueId","arenaRegulationId","arenaRank","arenaSkillPreference","arenaAutoCompare","arenaUnlimited","resultLimit","perfectRate","missCount"} or not {"goal","musicId","scoreId","budgetMs"}<=set(v):raise InputError("存在未支持的计算条件")
        result_limit=v.get('resultLimit',3)
        if type(result_limit) is not int or result_limit not in (3,10):raise InputError('请选择 3 项或 10 项结果')
        mode=v.get("mode","free")
        if mode not in ("free","challenge","trial","arena"):raise InputError("请选择受支持的演出模式")
        if mode!='trial' and 'trialMusicId' in v:raise InputError('试炼曲条件只能用于试炼模式')
        if v.get("goal") not in ["pt","score","power","items","challengePt"]:raise InputError("请选择受支持的目标")
        for name in ["musicId","scoreId","budgetMs"]:
            if type(v.get(name)) is not int:raise InputError("歌曲、活动和预算必须是有效整数")
        maximum=600000 if mode!='arena' or v.get('arenaAutoCompare') is True else 30000
        unlimited=v['budgetMs']==0 and (mode!='arena' or v.get('arenaAutoCompare') is True and v.get('arenaUnlimited') is True)
        if not unlimited and not 3000<=v["budgetMs"]<=maximum:raise InputError("时间预算超出当前模式允许范围")
        song=next((s for s in self.songs if s["id"]==v["musicId"]),None)
        if not song or v["scoreId"] not in [d["scoreId"] for d in song["difficulties"]]:raise InputError("歌曲或难度不在当前真实数据中")
        if mode=='arena':
            from local_app.arena import normalize
            if 'perfectRate' in v or 'missCount' in v:raise InputError('预计 Perfect 率和 Miss 数仅用于自由演出和挑战演出')
            if clock is None:raise InputError('请先检查游戏资料以确认舞台时间')
            return dict(normalize(self,v,clock),resultLimit=result_limit)
        if any(k in v for k in ('arenaLeagueId','arenaRegulationId','arenaRank','arenaSkillPreference','arenaAutoCompare','arenaUnlimited')):raise InputError('当前模式不能使用舞台条件')
        if type(v.get('eventId'))is not int:raise InputError('请选择活动')
        selected=next((e for e in self.events if e["id"]==v["eventId"]),None)
        if selected is None:raise InputError("活动不在当前真实数据中")
        result={**{k:v[k] for k in ["goal","musicId","scoreId","eventId","budgetMs"]},"mode":mode,"resultLimit":result_limit}
        if 'perfectRate' in v:
            rate=v['perfectRate']
            if type(rate) not in (int,float) or not 0<=rate<=100:raise InputError('预计 Perfect 率须为 0 到 100 之间的数字')
            if rate!=100:result['perfectRate']=rate
        if 'missCount' in v:
            misses=v['missCount']
            if type(misses) is not int or not 0<=misses<2**53:raise InputError('预计 Miss 数须为非负整数')
            if misses:result['missCount']=misses
        if mode=='trial':
            if not selected.get('trialSupported'):raise InputError('请选择资料完整的试炼活动')
            if v['goal']!='score':raise InputError('试炼乐曲按单次最高分配队')
            if result.get('missCount'):raise InputError('试炼最高分暂不支持 Miss 情景；请设为 0')
            if any(k in v for k in ('challengeMusicId','challengeConsumption')):raise InputError('试炼乐曲不使用挑战 PT')
            identity=v.get('trialMusicId')
            if type(identity)is not int or {'trialMusicId':identity,'musicId':v['musicId']} not in selected['trialSongs']:raise InputError('请选择活动指定试炼曲')
            boost=v.get('boost',0)
            if type(boost)is not int or boost not in self.boost_counts:raise InputError('Boost 档位不在真实规则表中')
            return dict(result,trialMusicId=identity,boost=boost)
        if v['goal']=='challengePt' and (mode!='free' or not selected['earnChallengePt']):
            raise InputError('仅挑战活动的自由演出可获取挑战 PT')
        if v['goal']=='items' and not selected[mode+'Items']:
            raise InputError('所选活动没有可确定的单局徽章奖励')
        if mode=="challenge":
            if "boost" in v:raise InputError("挑战演出使用挑战 PT，不使用 Boost")
            if not selected["challengeSupported"]:raise InputError(selected["challengeReason"])
            if v["goal"]=="power":raise InputError("挑战演出不支持综合力目标")
            identity=v.get("challengeMusicId");consumed=v.get("challengeConsumption")
            if type(identity)is not int or {"challengeMusicId":identity,"musicId":v["musicId"]} not in selected["challengeSongs"]:raise InputError("请选择所选活动的指定挑战歌曲")
            if type(consumed)is not int or consumed not in self.challenge_counts:raise InputError("请选择资料中允许的挑战 PT 消耗档位")
            return dict(result,challengeMusicId=identity,challengeConsumption=consumed)
        if not selected["supported"]:raise InputError("此活动的自由演出规则暂不支持")
        if "challengeMusicId" in v or "challengeConsumption" in v:raise InputError("自由演出不能使用挑战消耗条件")
        boost=v.get("boost",0)
        if type(boost)is not int or boost not in self.boost_counts:raise InputError("Boost 档位不在真实规则表中")
        return dict(result,boost=boost)

    def accept_native_options(self,validation):
        self.boosts=validation["boostOptions"]
        options=validation["challengeOptions"]
        if {o["count"] for o in options}!=self.challenge_counts:raise InputError("挑战消耗规则与计算引擎不一致，保留旧资料")
        self.challenge_options=sorted(options,key=lambda o:o["count"])

    def rebind(self,report):
        import copy
        result=copy.deepcopy(report);s=result["snapshot"]
        s["datasetId"]=self.data_sha
        self.refresh_coverage(s["player"])
        result["datasetBinding"]={"datasetId":self.data_sha,"modelSha256":MODEL_SHA,
                                  "policy":"p3-conservative-content-only/1","sourceCultivationPreserved":True}
        return result

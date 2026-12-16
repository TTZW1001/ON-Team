"""Future manual editor boundary; records explicit overrides, never defaults or formulas."""
import copy
import hashlib
import json
from adapters.otonote import InputError, integer

FORMAT="ournotes-team-up.cultivation-overrides/1"

def apply_overrides(report,patch):
    if not isinstance(patch,dict) or patch.get("format")!=FORMAT:
        raise InputError("手动养成修订格式不支持")
    if patch.get("baseRevision")!=report["snapshot"]["revision"]:
        raise InputError("卡库已变化，请重新确认手动修订")
    changes=patch.get("changes")
    if not isinstance(changes,list) or not 1<=len(changes)<=1000:raise InputError("修订数量无效")
    result=copy.deepcopy(report)
    # Detach even legacy in-memory reports whose snapshot and source facts shared nested objects.
    result["snapshot"]=copy.deepcopy(report["snapshot"])
    seen=set();reviewed=[]
    for change in changes:
        if not isinstance(change,dict) or set(change)!={"kind","id","fields"}:raise InputError("修订字段无效")
        kind=change["kind"]
        if not isinstance(kind,str):raise InputError("修订目标无效")
        allowed={"level","rank","awake","liveSkillLevel","gekisouSkillLevel"} if kind=="members" else {"level","rank"} if kind=="snaps" else {"owned","level"} if kind=="bandItems" else set()
        identity=change["id"]
        if not (kind=="tgw" and type(identity) is int and identity==0):
            identity=integer(identity,"id")
        if (kind,identity) in seen:raise InputError("重复修订同一张卡")
        seen.add((kind,identity))
        fields=change["fields"]
        if kind in ("characterRanks","tgw"):
            if not isinstance(fields,dict) or set(fields)!={"value"} or (kind=="tgw")!=(identity==0):
                raise InputError("评级修订无效")
            value=integer(fields["value"],"value")
            player=result["snapshot"]["player"]
            if kind=="tgw":player["vipRank"]=value
            else:
                values=player["characterRanks"]["values"]
                row=next((r for r in values if r["id"]==identity),None)
                if row is None:
                    values.append({"id":identity,"value":value})
                    values.sort(key=lambda r:r["id"])
                else:row["value"]=value
                player["characterTotalRank"]=None
            reviewed.append(copy.deepcopy(change))
            continue
        if not allowed:raise InputError("修订目标不支持")
        if kind=="bandItems":
            if not isinstance(fields,dict) or set(fields)!={"owned","level"}:raise InputError("请一起确认乐器拥有状态与实际等级")
            owned,level=fields['owned'],fields['level']
            if owned is not None and type(owned)is not bool:raise InputError("乐器拥有状态无效")
            if (owned is True and (type(level)is not int or level<1)) or (owned is not True and level is not None):raise InputError("已拥有乐器需填写等级，未拥有或未知时不填写等级")
            rows=result['snapshot']['player']['bandItemFacts']['values']
            row=next((r for r in rows if r['id']==identity),None)
            if row is None:row={'id':identity};rows.append(row)
            row.update(owned=owned,level=level);reviewed.append(copy.deepcopy(change))
            result['manualItemOverrides']=sorted(set(result.get('manualItemOverrides',[]))|{identity});continue
        row=next((r for r in result["snapshot"]["eligible"][kind] if r["id"]==identity),None)
        if row is None or not isinstance(fields,dict) or not fields or set(fields)-allowed:raise InputError("修订目标或字段无效")
        for field,value in fields.items():row[field]=integer(value,field)
        if 'level' in fields:
            # User-selected level is an independent override; retained raw exp
            # would falsely claim this level was observed. Source facts stay intact.
            row['exp']=None
        reviewed.append({"kind":kind,"id":identity,"fields":dict(fields)})
    result["manualCultivation"]={"format":FORMAT,"baseRevision":patch["baseRevision"],"changes":reviewed}
    encoded=json.dumps(result["manualCultivation"],sort_keys=True,separators=(",",":")).encode()
    result["snapshot"]["revision"]=patch["baseRevision"]+":manual:"+hashlib.sha256(encoded).hexdigest()
    # Caller MUST run the upstream strict resolver before committing; this does not guess Master caps.
    return result

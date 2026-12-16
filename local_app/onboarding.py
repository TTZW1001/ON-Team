"""First-use explanations and explicit account facts. No game calculations."""
import copy
import json
import uuid
from adapters.otonote import InputError, _pairs, convert

class SetupError(InputError):
    pass

def raw_export_summary(value):
    """Recognize an envelope only, without trusting source or projected growth."""
    if not isinstance(value,str) or len(value.encode('utf-8'))>16*1024**2:
        raise SetupError('请选择不超过 16 MiB 的卡库 JSON 文件。')
    try:profile=json.loads(value.lstrip('\ufeff'),object_pairs_hook=_pairs,
        parse_constant=lambda _:(_ for _ in ()).throw(ValueError('nonfinite')))
    except (ValueError,TypeError):return None
    if not isinstance(profile,dict) or profile.get('format')!='ournotes-growth-snapshot':return None
    source=profile.get('source');growth=profile.get('growth')
    if not isinstance(source,dict) or source.get('region')!='TW/HK/MO' or source.get('serverId','global-hmt')!='global-hmt' or source.get('edition','global')!='global':
        raise SetupError('这份独立导出文件不是目前支持的港澳台服卡库。原文件没有修改。')
    if not isinstance(growth,dict) or any(not isinstance(growth.get(k),list) or len(growth[k])>10000 for k in ('memberCards','supportCards')):
        raise SetupError('已识别独立导出格式，但没有完整的成员卡和留影列表。请检查下载是否完成。')
    return {'members':len(growth['memberCards']),'snaps':len(growth['supportCards'])}

def read_profile(value):
    if not isinstance(value,str) or len(value.encode("utf-8"))>16*1024**2:
        raise SetupError("请选择不超过 16 MiB 的 OtoNote 卡库文件。")
    if raw_export_summary(value) is not None:
        raise SetupError('已识别独立工具导出的养成文件。请先复制已有卡库，进入首页后从“我的卡库 → 从 OtoNote 更新卡库”选择这个文件；无需重新登录或重新导出。')
    raw=value.encode("utf-8")
    profile=None
    try:
        profile=json.loads(value.lstrip("\ufeff"),object_pairs_hook=_pairs,
            parse_constant=lambda _:(_ for _ in ()).throw(ValueError("nonfinite")))
        convert(profile,raw)
    except Exception as error:
        if isinstance(profile,dict) and profile.get("serverId") not in (None,"global-hmt"):
            raise SetupError("目前支持港澳台服的卡库。请选择 OtoNote 导出的对应区服 JSON 文件。") from error
        raise SetupError("无法识别这个卡库文件。请在 OtoNote 导出个人养成 JSON，再重新选择；无需填写账号密码。") from error
    return raw

def explain(error,operation):
    if isinstance(error,SetupError):return str(error)
    message=str(error)
    if operation=="migrate":
        return "未能导入旧版数据。请选择以前解压本工具、保存着卡库的完整文件夹；原文件已保留，不会覆盖已有卡库。"
    if "卡库版本与当前已审核数据不一致" in message:
        return "卡库文件已识别，但配套游戏资料还未准备好。请使用新版工具重新选择这个文件；无需重新导出卡库。原文件没有被修改。"
    if any(word in message for word in ["版本","规则","模型","摘要","兼容","schema"]):
        return "游戏资料暂未通过版本或完整性检查。请稍后重试；若仍失败，可能需要等待工具支持新的游戏版本。现有数据已保留。"
    if isinstance(error,(OSError,TimeoutError)) or "urlopen" in message:
        return "暂时无法取得游戏资料。请检查网络连接后重试；已下载并通过检查的资料会保留，无需重新选择卡库。"
    return "卡库暂未通过检查。请确认导出包含成员卡、留影及实际养成信息，然后重新导出再试。原文件没有被修改。"

def item_questions(report,catalog):
    facts={r["id"]:r for r in report["snapshot"]["player"]["bandItemFacts"]["values"]}
    groups={}
    bands={v["id"]:v["name"] for v in catalog.bands}
    for row in catalog.tables["MasterBandItem"]:
        identity=row["_id"];fact=facts.get(identity)
        if fact and type(fact.get("owned")) is bool and (not fact["owned"] or fact.get("level") is not None):continue
        band=row["_bandId"]
        group=groups.setdefault(band,{"band":bands.get(band,"乐队"),"items":[]})
        levels=sorted({r["_level"] for r in catalog.tables["MasterBandItemLevel"] if r["_bandItemId"]==identity})
        group["items"].append({"id":identity,"name":catalog.items.get(identity,"乐队道具"),"levels":levels})
    return list(groups.values())

def apply_items(report,catalog,answers):
    questions={item["id"]:item for group in item_questions(report,catalog) for item in group["items"]}
    if not isinstance(answers,list) or len(answers)!=len(questions):raise SetupError("请逐项确认这些道具，不能把未填写的项目当作未拥有。")
    resolved={}
    for answer in answers:
        if not isinstance(answer,dict) or set(answer)!={"id","owned","level"} or type(answer["id"])is not int or answer["id"] not in questions or answer["id"] in resolved:
            raise SetupError("道具确认内容已变化，请重新核对后再保存。")
        owned=answer["owned"];level=answer["level"]
        if type(owned)is not bool or (owned and (type(level)is not int or level not in questions[answer["id"]]["levels"])) or (not owned and level is not None):
            raise SetupError("已拥有的道具需要选择真实等级；未拥有的道具不用填写等级。")
        resolved[answer["id"]]=copy.deepcopy(answer)
    result=copy.deepcopy(report);player=result["snapshot"]["player"]
    known={r["id"]:r for r in player["bandItemFacts"]["values"]};known.update(resolved)
    player["bandItemFacts"]={"coverage":"complete","values":[known[i] for i in sorted(known)]}
    result["manualFacts"]={"source":"explicit first-use instrument answers","sourceSha256":report["source"]["sha256"],"bandItemResponses":list(resolved.values())}
    result["snapshot"]["revision"]=report["source"]["sha256"]+":initial:"+uuid.uuid4().hex
    return result

def other_issues(validation):
    notices=[]
    for issue in validation.get("missing",[])+validation.get("errors",[]):
        path=issue.get("path","") if isinstance(issue,dict) else str(issue)
        if "bandItem" in path:continue
        if "character" in path:notice="角色评级信息不完整。请先在 OtoNote 补齐评级后重新导出。"
        elif "vipRank" in path:notice="缺少 TGW 等级。请在 OtoNote 核对实际等级后重新导出。"
        elif "members" in path or "snaps" in path:notice="部分成员卡或留影缺少有效养成信息。请在 OtoNote 补齐等级、觉醒、特训及技能后重新导出。"
        else:notice="还有必要的养成信息没有取得。请在 OtoNote 核对完整卡库并重新导出，不需要将卡牌设为满级。"
        if notice not in notices:notices.append(notice)
    return notices

"""Explicitly reviewed historical public releases for first-use imports.

Only public content hashes and provenance are shipped. No game or account bytes.
The historical pair was cross-checked against Haneoka's raw client tables in P3;
its exact hashes replace a moving 'latest' identity, never the model/rule gates.
"""
import json
import uuid
from adapters.otonote import InputError, convert, _pairs
from local_app.data import Catalog, DATA_SHA, MODEL_SHA, export_master
from local_app.onboarding import SetupError
from local_app.updates import download, sha, write_json

MASTER="7056553fc79b23a582c47360ffaa74d3"
REPLAY="https://storage.bdon.moe/moenotes/music-data/replay/001e2562da496e6d7375d0229c3a2e0d327d088a2583da05836b58412555cc84/"
IDENTITY={"server":"intl","releaseId":"r-4a2ca6bc753569cf32e9","sourceId":"v70-36f0a443de16-99597b4725e9-m8f4a57687412-n9ee9059e"}
FILES={
    "replay-manifest.json":(REPLAY+"manifest.json","001e2562da496e6d7375d0229c3a2e0d327d088a2583da05836b58412555cc84",95401),
    "deck-data.json":(REPLAY+"deck-data.json","c5d6a372914a8c1bd359959f08b7c674422d88769d1e21b501632f122a273a00",4026541),
    "metadata.json":("https://haneoka.org/api/v1/team-builder/intl?release=r-4a2ca6bc753569cf32e9","be5afe7823bd34253dea85be5ac74f4e7e997195cc16d3f3b69735afd7780b58",4935522),
}

def select_for_import(raw,store,transport=download):
    catalog=store.load()
    try:
        catalog.prepare(raw,False)
        return catalog,False
    except InputError as error:
        if str(error)!="卡库版本与当前已审核数据不一致，请先取得匹配版本资料":raise
        # A release mismatch may have an explicitly reviewed historical match.
        # Other invalid fields still fail in the unchanged converter/native gate.
        report=convert(json.loads(raw.decode("utf-8-sig"),object_pairs_hook=_pairs),raw)
    release=report["source"]["sourceReleaseId"]
    if export_master(release)!=MASTER:
        raise SetupError("卡库文件已识别，但还没有找到适用于这份卡库的已支持游戏资料。反复重试或换同一个文件无法解决；请保留原文件，等待工具更新。原文件没有被修改。")
    key=sha((FILES["deck-data.json"][1]+FILES["metadata.json"][1]).encode())
    destination=store.root/key
    stage=store.root/("staging-"+uuid.uuid4().hex);stage.mkdir()
    try:
        receipts=[]
        for name,(address,digest,size) in FILES.items():
            cached=destination/name
            value=cached.read_bytes() if cached.is_file() and not cached.is_symlink() else b""
            cache_hit=sha(value)==digest and len(value)==size
            if not cache_hit:value,_,_=transport(address,size)
            if sha(value)!=digest or len(value)!=size:
                raise SetupError("卡库文件已识别，但配套游戏资料下载不完整，尚未导入。请检查网络后重试；你的原文件和已保存卡库都不会改变。")
            json.loads(value);(stage/name).write_bytes(value)
            receipts.append({"file":name,"url":address,"sha256":digest,"bytes":size,"cacheHit":cache_hit})
        replay=json.loads((stage/"replay-manifest.json").read_bytes())
        data=json.loads((stage/"deck-data.json").read_bytes())
        if (replay["deckData"]["sha256"]!=FILES["deck-data.json"][1]
                or data["provenance"]["master"]["version"]!=MASTER):
            raise ValueError("已审核历史版本的谱面或 Master 不匹配")
        write_json(stage/"bundle.json",{"format":"ournotes-local.dataset-bundle/1",
            "dataSha256":FILES["deck-data.json"][1],"metadataSha256":FILES["metadata.json"][1],
            "identity":IDENTITY,"masterVersion":MASTER,"resourceVersion":"1.0.6.701.300eb568",
            "modelSha256":MODEL_SHA,"baselineSha256":DATA_SHA,"receipts":receipts,
            "policy":"p4-reviewed-historical-exact-hashes/1","accountUsed":False,"privateKeysUsed":False,
            "reviewEvidence":{"rawClientManifestSha256":"24cb3c26ec8e6a7067b986f05ba5108fdc3da3681173faa71cf383e4045c480a",
                "note":"P3 cross-source raw table verification; historical content, not a current release or clock"}})
        candidate=Catalog(stage) # unchanged full model, schema, rule and cross-source ID gates
        candidate.prepare(raw,False) # exact source binding, no assumed personal facts
        if destination.is_symlink():raise ValueError("历史资料缓存路径无效")
        if not destination.exists():stage.rename(destination)
        else:
            # All bytes passed before replacing any damaged public cache file.
            for name in [*FILES,"bundle.json"]:(stage/name).replace(destination/name)
        candidate=Catalog(destination)
        store.commit(candidate)
        return candidate,True
    finally:
        if stage.exists():
            for file in stage.iterdir():file.unlink()
            stage.rmdir()

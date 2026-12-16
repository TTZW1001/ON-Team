"""Public decoded Master + release-pinned chart/ACB metadata, projected by nnnotes.

No game authentication, private keys, audio decoding or remote executable code.
"""
import hashlib
import json
import re
import struct
import time
import urllib.error
from pathlib import Path
from urllib.parse import quote
from local_app.data import DATA,MODEL_SHA,DATA_SHA
from local_app.compatibility import OPTIONAL_EMPTY_TABLES, check_metadata, validate_master

REPOSITORY='StarMoe-org/moenotes-masterdata'
COMMITS='https://api.github.com/repos/'+REPOSITORY+'/commits?path=hk-tw-mo&per_page=1'
FORMAT='ournotes-public-projection/1'
PUBLIC_FORMAT='ournotes-public-git-projection/1'
class MasterPending(ValueError):pass

def sha(raw):return hashlib.sha256(raw).hexdigest()

class PublicRead:
    def __init__(self,root,transport,stop,progress,*,wait_for_idle=None):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        if self.root.is_symlink() or getattr(self.root.lstat(),'st_file_attributes',0)&0x400:raise ValueError('公开资料缓存目录无效')
        self.transport=transport;self.stop=stop;self.progress=progress;self.started=time.monotonic();self.bytes=0;self.receipts=[]
        self.wait_for_idle=wait_for_idle or (lambda: None)
    def get(self,url,limit,*,blob=None,identity=None,cache=True,expected=None):
        self.wait_for_idle()
        if self.stop.is_set():raise ValueError('已停止资料更新')
        if time.monotonic()-self.started>900:raise ValueError('本次资料生成超过时间预算，已保留旧资料；已下载部分会在重试时复用')
        key=hashlib.sha256(('git:'+blob if blob else url).encode()).hexdigest()
        path=self.root/(key+'.data');record=self.root/(key+'.json');raw=None;headers={};cached=False;elapsed=0
        if cache and path.is_file() and record.is_file() and not path.is_symlink() and not record.is_symlink() and path.stat().st_size<=limit:
            meta=json.loads(record.read_bytes());candidate=path.read_bytes()
            if meta['sha256']==sha(candidate):raw=candidate;headers=meta['headers'];cached=True
        if raw is None:
            for attempt in range(2):
                try:
                    raw,headers,elapsed=self.transport(url,limit);break
                except (urllib.error.URLError,TimeoutError) as error:
                    if attempt or isinstance(error,urllib.error.HTTPError) and error.code not in (502,503,504):raise
                    if self.stop.wait(.5):raise ValueError('已停止资料更新') from error
            self.bytes+=len(raw)
        if len(raw)>limit or self.bytes>96*1024**2:raise ValueError('公开资料下载超过本轮大小上限')
        if expected and sha(raw)!=expected:raise ValueError('公开资源摘要不匹配，未生成计算资料')
        if blob and hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()!=blob:raise ValueError('公开 Git 文件与固定提交不符')
        if identity:
            h={k.lower():v for k,v in headers.items()}
            if h.get('x-haneoka-release-id')!=identity['releaseId'] or h.get('x-haneoka-source-id')!=identity['sourceId']:
                raise ValueError('公开资源与所选发布版本不一致')
        small={k:v for k,v in headers.items() if k.lower() in ('date','age','etag','x-haneoka-release-id','x-haneoka-source-id')}
        receipt={'url':url,'sha256':sha(raw),'bytes':len(raw),'headers':small,'cacheHit':cached,'elapsedSeconds':elapsed}
        self.receipts.append(receipt)
        if cache and not cached:
            temp=path.with_suffix('.tmp');temp.write_bytes(raw);temp.replace(path)
            temp=record.with_suffix('.tmp');temp.write_text(json.dumps(receipt),encoding='utf-8');temp.replace(record)
        return raw
    def doc(self,*args,**kwargs):return json.loads(self.get(*args,**kwargs))
    def prune(self):
        files=sorted(self.root.glob('*.data'),key=lambda p:p.stat().st_mtime,reverse=True);total=0
        for i,path in enumerate(files):
            total+=path.stat().st_size
            if i<1600 and total<=144*1024**2:continue
            if not re.fullmatch(r'[a-f0-9]{64}\.data',path.name) or path.is_symlink() or path.resolve().parent!=self.root.resolve():continue
            path.unlink();path.with_suffix('.json').unlink(missing_ok=True)

def source_url(identity,path):
    return 'https://haneoka.org/api/v1/servers/intl/sources/'+quote(path,safe='/')+'?release='+identity['releaseId']

def duration(reader,identity,cue):
    """Read only the public first ACB chunk's cue-table metadata; no HCA key."""
    from nnnotes.formats import cri,acb
    if not isinstance(cue,str) or not re.fullmatch('[A-Za-z0-9_-]{1,100}',cue):raise ValueError('歌曲音频资料名称无效')
    source='Assets/AddressableResources/Cri/Sound/MusicScore/'+cue+'.asset'
    descriptor=reader.doc(source_url(identity,source),2*1024**2,identity=identity)
    if descriptor.get('sourcePath')!=source:raise ValueError('歌曲音频来源路径不匹配')
    items=[r for r in descriptor.get('outputs',[]) if r.get('type')=='TextAsset' and r.get('path','').endswith('/'+cue+'-001.bytes')]
    if len(items)!=1:raise ValueError('歌曲缺少可验证的音频时长头，暂不生成错误时长')
    item=items[0];prefix='runtime/unity/'+source+'/'
    if not item['path'].startswith(prefix) or '..' in item['path'].split('/') or not re.fullmatch('[a-f0-9]{64}',item.get('sha256','')):raise ValueError('歌曲音频头的公开声明无效')
    url='https://haneoka.org/runtime/intl/'+quote(item['path'].removeprefix('runtime/'),safe='/')+'?release='+identity['releaseId']
    raw=reader.get(url,1024**2,identity=identity,expected=item['sha256'])
    payload=cri.split_acb([raw]) # upstream SplitAcbLoader; only public metadata, not an SDK secret
    if len(payload)<32:raise ValueError('歌曲音频头不完整')
    # Bound the untrusted table counts before calling the existing ACB parser.
    columns,_,rows=struct.unpack_from('>HHI',payload,24)
    if columns>512 or rows>4096:raise ValueError('歌曲音频头规模无效')
    head=acb.utf_table(payload)[0]
    tables={}
    for name in ('CueNameTable','CueTable'):
        raw_table=head.get(name,b'')
        if len(raw_table)<32:raise ValueError('歌曲时长表缺失')
        columns,_,rows=struct.unpack_from('>HHI',raw_table,24)
        if columns>512 or rows>4096:raise ValueError('歌曲时长表规模无效')
        tables[name]=acb.utf_table(raw_table)
    names=tables.get('CueNameTable',[]);cues=tables.get('CueTable',[])
    matched=[cues[r['CueIndex']]['Length'] for r in names if r.get('CueName')==cue and type(r.get('CueIndex'))is int and 0<=r['CueIndex']<len(cues)]
    if len(matched)!=1 or type(matched[0])is not int or not 0<matched[0]<3600000:raise ValueError('未取得可靠的歌曲音频长度')
    return matched[0],{'cue':cue,'source':source,'descriptorSha256':sha(json.dumps(descriptor,sort_keys=True,separators=(',',':')).encode()),'headerSha256':sha(raw),'lengthMs':matched[0]}

def latest_master_commit(reader):
    commits=reader.doc(COMMITS,512*1024,cache=False)
    commit=commits[0]['sha']
    if not re.fullmatch('[a-f0-9]{40}',commit):raise ValueError('公开 Master 提交身份无效')
    return commit

def generate(stage,client,identity,metadata,reader,*,commit=None,previous=None):
    from nnnotes.musicdata import deckdata
    from nnnotes import __version__
    target=client['master']['systemVersion'] if client else None
    resource=client['addressables']['catalogHash'] if client else identity['sourceId']
    producer=FORMAT if client else PUBLIC_FORMAT
    if commit is None:commit=latest_master_commit(reader)
    tree=reader.doc('https://api.github.com/repos/'+REPOSITORY+'/git/trees/'+commit+'?recursive=1',2*1024**2)
    if tree.get('truncated'):raise ValueError('公开 Master 文件清单不完整')
    entries={r['path']:r for r in tree['tree'] if r['type']=='blob'}
    base='https://raw.githubusercontent.com/'+REPOSITORY+'/'+commit+'/'
    def git(path,limit=6*1024**2):
        entry=entries.get(path)
        if not entry or entry.get('size',limit+1)>limit:raise ValueError('公开 Master 文件缺失或过大：'+path)
        return reader.get(base+path,limit,blob=entry['sha'])
    versions=json.loads(git('current_version.json',128*1024))['regions']['hk-tw-mo']
    # Decoded Master and runtime assets have independent release lifecycles.
    # Match every original Master table hash below; charts and timing headers
    # are fetched from the actual Haneoka resource release, never the Git catalog.
    if target is not None and versions['version']!=target:raise MasterPending('公开解码 Master 与卡牌资料版本尚未对齐')
    target=versions['version']
    checked_client={'versionName':versions['client_version']}
    # Version code is provenance only. A resource pointer does not authenticate
    # the decoded Master or the game-client version.
    code=re.match(r'v([0-9]{1,9})-',identity['sourceId'])
    if code:
        checked_client['versionCode']=int(code[1])
    manifest_raw=git('hk-tw-mo/MasterManifest.json',256*1024);manifest=json.loads(manifest_raw)
    if manifest['version']!=target or sha(manifest_raw)!=versions['manifest_sha256']:raise ValueError('公开 Master 清单不匹配')
    encrypted={r['name']:r['hash'] for r in manifest['files']}
    if client:
        archive={r['file']:r['sha256'] for r in client['master']['tables']}
        if encrypted!=archive:raise ValueError('公开 Master 原始表与独立资料源不一致')
    else:
        # This producer explicitly trusts the public decoded Git commit, NOT a
        # missing game-client manifest. Keep its proof distinct from FORMAT.
        (stage/'public-master-manifest.json').write_bytes(manifest_raw)
    files={};names=[n for n,_ in deckdata.TABLES];extras=['MasterSound','MasterSoundCueSheet']
    has_trial='MasterTryMusic.bin' in encrypted
    if has_trial:extras.append('MasterTryMusic')
    optional=OPTIONAL_EMPTY_TABLES
    missing=[]
    for i,name in enumerate(dict.fromkeys(names+extras)):
        if name+'.bin' not in encrypted:
            if name in optional:missing.append(name);continue
            raise ValueError('缺少必要 Master 表：'+name)
        files[name+'.json']=git('hk-tw-mo/'+name+'.json')
        if i%10==0:reader.progress('正在更新卡牌与规则资料…')
    source=deckdata.MasterSource('api','verified public Git snapshot',target,encrypted,lambda wanted:{n:files[n] for n in wanted},True)
    reader.wait_for_idle()
    tables,hashes=deckdata.read_master(source,None,[n for n in names+extras if n not in missing])
    for name in missing:tables[name]=[]
    check_metadata(metadata)
    if metadata['identity']!=identity:raise ValueError('名称资料与发布身份不匹配')
    trial_music=[]
    for r in tables.get('MasterTryMusic',[]):
        # Keep unknown timed variants out of the existing trial mode.
        if r['_startAt'] or r['_endAt'] or r['_liveMusicType'] not in (1,2,3,4,5,99):continue
        if not any(e['_id']==r['_eventId'] and e['_eventType']==2 for e in tables['MasterEvent']):continue
        trial_music.append({'id':r['_id'],'eventId':r['_eventId'],'liveMusicId':r['_liveMusicId'],
                            'musicType':r['_liveMusicType'],'startAt':0,'endAt':0})
    # Apply the same rule policy before the much larger chart and timing fetch.
    exporter={'name':'nnnotes','version':__version__,'chartFormat':'nnnotes.live-score/1'}
    candidate=deckdata.build(tables,[],{'region':'tw','client':checked_client,'exporter':exporter,
        'deck':{'sourceSha256':MODEL_SHA}})
    baseline=DATA.read_bytes()
    if sha(baseline)!=DATA_SHA:raise ValueError('本机校验基线损坏')
    validate_master(json.loads(deckdata.encode(candidate)),json.loads(baseline),allow_isolation=True)

    previous_charts={};previous_audio={}
    same_resources=False
    if previous is not None and previous.data['provenance']['exporter']==exporter:
        previous_charts={chart['scoreId']:chart for chart in previous.data['charts']}
        manifest=previous.manifest or {}
        projection=previous.data['provenance'].get('publicProjection',{})
        # Haneoka's sourceId identifies the game snapshot. The publication ID
        # can change independently, including for website-only changes.
        same_resources=(manifest.get('producer')==producer and manifest.get('resourceVersion')==resource
                        and previous.identity['server']==identity['server']
                        and previous.identity['sourceId']==identity['sourceId']
                        and projection.get('masterCommit')==commit and projection.get('manifestSha256')==sha(manifest_raw))
        if same_resources:
            proof=(previous.path.parent/'public-build.json').read_bytes()
            same_resources=sha(proof)==manifest['publicBuildSha256']
            if same_resources:
                previous_audio={record['musicId']:record for record in json.loads(proof)['audio']}

    sounds={r['_id']:r for r in tables['MasterSound']};sheets={r['_id']:r for r in tables['MasterSoundCueSheet']}
    lengths={};audio=[]
    from concurrent.futures import ThreadPoolExecutor
    def read_duration(music):
        sound=sounds.get(music.get('_musicSoundID'))
        sheet=sheets.get(sound.get('_soundCueSheetID')) if sound else None
        cue=sheet.get('_cueSheetName') if sheet else None
        if not cue:return music,None,None,False
        evidence=previous_audio.get(music['_id'])
        if evidence and evidence['cue']==cue:
            return music,evidence['lengthMs'],evidence,True
        try:return music,*duration(reader,identity,cue),False
        except urllib.error.HTTPError as error:
            if error.code!=404:raise
            return music,None,None,False
    with ThreadPoolExecutor(max_workers=2) as downloads:
      checked=0
      for i,(music,ms,evidence,reused) in enumerate(downloads.map(read_duration,tables['MasterLiveMusic'])):
        if ms is None:continue
        audio.append({'musicId':music['_id'],**evidence})
        for field in ('_easyID','_normalID','_hardID','_expertID'):lengths[str(music[field])]=ms
        if not reused:
            if checked%5==0:reader.progress(f'正在核对歌曲时长 {i+1} / {len(tables["MasterLiveMusic"])}…')
            checked+=1
    charts=[]
    def read_chart(row):
        filename=row['_musicScoreTextFileName']
        if not isinstance(filename,str) or not re.fullmatch(r'\d{4,8}/\d{4,8}_0[0-3]',filename):return None,False
        key='Live/MusicScore/'+filename
        old=previous_charts.get(row['_id'])
        if old and old['asset']['key']!=key:old=None
        if same_resources and old:
            return old,True
        path='Assets/AddressableResources/Live/MusicScore/'+filename+'.bytes'
        try:
            raw=reader.get('https://haneoka.org/assets/intl/'+path+'?release='+identity['releaseId'],1024**2,identity=identity)
        except urllib.error.HTTPError as error:
            if error.code!=404:raise
            return None,False
        if old and old['asset']['sha256']==sha(raw):
            return old,False
        reader.wait_for_idle()
        return deckdata.chart_record(row['_id'],key,raw),False
    score_rows=tables['MasterLiveMusicScore']
    downloadable=[row for row in score_rows if str(row['_id']) in lengths]
    with ThreadPoolExecutor(max_workers=2) as downloads:
      checked=0
      for i,(chart,reused) in enumerate(downloads.map(read_chart,downloadable)):
        if chart is None:continue
        charts.append(chart)
        if not reused:
            if checked%12==0:reader.progress(f'正在检查谱面 {i+1} / {len(tables["MasterLiveMusicScore"])}…')
            checked+=1
    present={c['scoreId'] for c in charts}
    missing_charts={r['_id'] for r in score_rows}-present
    if not present:
        raise MasterPending('本次发布暂无可验证的谱面，保留旧资料')
    lengths={key:ms for key,ms in lengths.items() if int(key) in present}
    charts.sort(key=lambda chart:chart['scoreId'])
    provenance={'region':'tw','client':checked_client,
        'catalog':{'resourceVersion':resource,'sha256':None},'master':{'source':'public-decoded-git','version':target,'tables':{k:{'sha256':v} for k,v in hashes.items()}},
        'exporter':exporter,
        'deck':{'name':'ournotes-deck','sourceSha256':MODEL_SHA,'commit':'79323938022a1a586e259376de5fb60c6c688c8b'},
        'replay':{'musicLengthsMs':lengths,'musicLengthSource':'same-release public ACB CueTable.Length; no audio decoding'},
        'publicProjection':{'format':producer,'masterCommit':commit,'haneokaIdentity':identity,'manifestSha256':sha(manifest_raw),
            'decodedMasterResourceVersion':versions['resource_version'], 'missingScoreIds':sorted(missing_charts)}}
    if trial_music:provenance['trialMusic']=trial_music
    candidate.update(provenance=provenance,charts=charts)
    reader.wait_for_idle()
    raw=deckdata.encode(candidate);(stage/'deck-data.json').write_bytes(raw)
    evidence={'format':producer,'masterCommit':commit,'masterVersion':target,'resourceVersion':resource,'client':provenance['client'],
        'manifestSha256':sha(manifest_raw),'audio':audio,'charts':len(charts),'receipts':reader.receipts}
    if same_resources and previous.identity!=identity:
        evidence['reusedResourcesFrom']={'identity':previous.identity,'dataSha256':previous.data_sha,
                                        'publicBuildSha256':previous.manifest['publicBuildSha256']}
    (stage/'public-build.json').write_text(json.dumps(evidence,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    return {'format':'ournotes-local.dataset-bundle/1','dataSha256':sha(raw),'metadataSha256':sha((stage/'metadata.json').read_bytes()),
        'identity':identity,'masterVersion':target,'resourceVersion':resource,'modelSha256':MODEL_SHA,'baselineSha256':DATA_SHA,
        'receipts':reader.receipts,'policy':'reviewed-rules-and-content/2','producer':producer,'publicBuildSha256':sha((stage/'public-build.json').read_bytes()),'accountUsed':False,'privateKeysUsed':False}

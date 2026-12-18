"""Local SDK configuration. Only a validated channel profile is persisted."""
import os,json,shutil,sys,subprocess,tempfile
import hashlib,io,urllib.request,urllib.parse,zipfile,http.client
from pathlib import Path
from p5.auth_owner import checked_runtime
from adapters.otonote import InputError

def copy_runtime(src,dst):
    checked_runtime(src)
    dst.mkdir(parents=True,exist_ok=False)
    manifest=dst/'FILES.sha256.json'
    shutil.copyfile(src/manifest.name,manifest)
    for name in json.loads(manifest.read_bytes()):
        if name.startswith('runtime/'):
            out=dst/name
            out.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(src/name,out)
    checked_runtime(dst)

PROFILE_URL='https://github.com/stonesver/ournotes-growth-exporter/releases/download/v0.2.0-alpha.2/ournotes-growth-source.zip'
PROFILE_SHA='563ad60a46d106b49c1a0390410b7d36316cce775209ebed43e62a87f0a14319'

class ReleaseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if urllib.parse.urlsplit(newurl).netloc!='release-assets.githubusercontent.com' or not newurl.startswith('https://'):
            raise InputError('登录配置下载地址异常，已停止。')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def fetch_profile():
    # Only the reviewed XML is read. No code or paths from the archive are installed.
    try:
        with urllib.request.build_opener(ReleaseRedirect).open(PROFILE_URL,timeout=15) as response:
            raw=response.read(65537)
    except (OSError,http.client.HTTPException):
        raise InputError('暂时无法从 GitHub 下载登录配置，请检查网络后重试。') from None
    if len(raw)>65536 or hashlib.sha256(raw).hexdigest()!=PROFILE_SHA:
        raise InputError('登录配置下载未通过完整性检查，已停止。')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return archive.read('ournotes-growth-source/sdk.bhk.xml')

def configure(value,resources=None):
    resources=resources or Path(sys.executable).resolve().parents[1]
    home=Path(os.environ['LOCALAPPDATA'])/'ON-Team-Components'
    path=value.get('path','').strip().strip('"')
    source=Path(path) if path else home/'sdk.xml'
    automatic=value.get('automatic') is True and not path and not source.exists()
    if not source.is_absolute() or str(source).startswith('\\\\'):raise InputError('请选择本地 SDK 文件')
    try:
        if source.is_dir():
            source=next((source/n for n in ('sdk.xml','sdk.bhk.xml') if (source/n).is_file()),source)
        if not automatic and (not source.is_file() or source.is_symlink() or source.suffix.lower()!='.xml' or source.stat().st_size>65536):raise ValueError()
        home.mkdir(exist_ok=True)
        if home.is_symlink() or home.is_junction():raise ValueError()
        exe=checked_runtime(resources/'auth-runtime')
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            candidate=Path(tmp)/'sdk.xml'
            if automatic:candidate.write_bytes(fetch_profile())
            else:shutil.copyfile(source,candidate)
            env={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP') if k in os.environ}
            env['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
            p=subprocess.run([exe,'-I','-B',resources/'auth/bridge.py'],cwd=resources/'auth',
                input=json.dumps(dict(action='probe',component=tmp)).encode(),env=env,capture_output=True,
                timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
            if p.returncode or json.loads(p.stdout)['type']!='authProbe':raise ValueError()
            if automatic or (path and not (home/'sdk.xml').exists()):
                candidate.rename(home/'sdk.xml')
            elif path:
                with tempfile.NamedTemporaryFile(dir=home,delete=False) as fp:
                    tmpfile=Path(fp.name)
                    fp.write(candidate.read_bytes())
                try:os.replace(tmpfile,home/'sdk.xml')
                finally:tmpfile.unlink(missing_ok=True)
        return {'message':'运行时、TLS 和港澳台服配置校验通过，未登录账号。'}
    except InputError:raise
    except (OSError,ValueError,KeyError,subprocess.TimeoutExpired):
        if automatic:raise InputError('登录配置未能校验或保存，请检查程序是否完整及本地目录权限。') from None
        raise InputError('组件校验失败，请选择完整的港澳台服 SDK XML 或其所在目录。') from None

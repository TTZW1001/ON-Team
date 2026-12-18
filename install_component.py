"""Local SDK configuration. Only a validated channel profile is persisted."""
import os,json,shutil,sys,subprocess,tempfile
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

def configure(value,resources=None):
    resources=resources or Path(sys.executable).resolve().parents[1]
    home=Path(os.environ['LOCALAPPDATA'])/'ON-Team-Components'
    path=value.get('path','').strip().strip('"')
    source=Path(path) if path else home/'sdk.xml'
    if not source.is_absolute() or str(source).startswith('\\\\'):raise InputError('请选择本地 SDK 文件')
    try:
        if source.is_dir():
            source=next((source/n for n in ('sdk.xml','sdk.bhk.xml') if (source/n).is_file()),source)
        if not source.is_file() or source.is_symlink() or source.suffix.lower()!='.xml' or source.stat().st_size>65536:raise ValueError()
        home.mkdir(exist_ok=True)
        if home.is_symlink() or home.is_junction():raise ValueError()
        exe=checked_runtime(resources/'auth-runtime')
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            candidate=Path(tmp)/'sdk.xml'
            shutil.copyfile(source,candidate)
            env={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP') if k in os.environ}
            env['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
            p=subprocess.run([exe,'-I','-B',resources/'auth/bridge.py'],cwd=resources/'auth',
                input=json.dumps(dict(action='probe',component=tmp)).encode(),env=env,capture_output=True,
                timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
            if p.returncode or json.loads(p.stdout)['type']!='authProbe':raise ValueError()
            if path and not (home/'sdk.xml').exists():
                with (home/'sdk.xml').open('xb') as fp:fp.write(candidate.read_bytes())
            elif path:
                with tempfile.NamedTemporaryFile(dir=home,delete=False) as fp:
                    tmpfile=Path(fp.name)
                    fp.write(candidate.read_bytes())
                try:os.replace(tmpfile,home/'sdk.xml')
                finally:tmpfile.unlink(missing_ok=True)
        return {'message':'运行时、TLS 和港澳台服配置校验通过，未登录账号。'}
    except (OSError,ValueError,KeyError,subprocess.TimeoutExpired):
        raise InputError('组件校验失败，请选择完整的港澳台服 SDK XML 或其所在目录。') from None

"""Frozen owner of a user-obtained isolated runtime. No credential HTTP interface."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import queue
import threading
import time
from urllib.parse import urlsplit

def checked_runtime(component):
    root=Path(component)
    if not root.is_absolute() or str(root).startswith(('\\\\','//')):
        raise ValueError('组件必须位于本机目录')
    pin=json.loads((Path(__file__).parent/'component-pin.json').read_bytes())
    manifest=root/'FILES.sha256.json'
    if manifest.is_symlink() or hashlib.sha256(manifest.read_bytes()).hexdigest()!=pin['runtimeManifestSha256']:
        raise ValueError('组件运行环境清单校验不符')
    for name,digest in json.loads(manifest.read_bytes()).items():
        # The probe does not read SDK XML. Runtime code/data are all pinned.
        if not name.startswith('runtime/'):continue
        path=root/name
        if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink() or any(p.is_symlink() or getattr(p.lstat(),'st_file_attributes',0)&0x400 for p in [path,*path.parents]):
            raise ValueError('运行环境路径不安全')
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise ValueError('运行环境文件校验不符')
    return root/'runtime/python.exe'

def run():
    process=None
    try:
        raw=sys.stdin.buffer.read(32769)
        if len(raw)>32768:raise ValueError('组件检查请求过大')
        value=json.loads(raw)
        live=value.get('action')=='login-once' if isinstance(value,dict) else False
        offline=value.get('action')=='offline-test' if isinstance(value,dict) else False
        allowed={'component','action','account','password','consent','clientVersionHint'} if live or offline else {'component','action'}
        if not isinstance(value,dict) or set(value)-allowed or value.get('action') not in ('probe','login-once','offline-test'):
            raise ValueError('真实认证未获兼容和授权验收；本构建不接受账号密码')
        if live and (os.environ.get('OURNOTES_LOCAL_ACCOUNT_SYNC')!='1' or value.get('consent') is not True):raise ValueError('explicit_native_login_required')
        if offline and os.environ.get('OURNOTES_SYNC_TEST')!='1':raise ValueError('offline_test_refused')
        exe=checked_runtime(Path(sys.executable).resolve().parents[1]/'auth-runtime')
        script=Path(sys.executable).resolve().parents[1]/'auth/bridge.py'
        env={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP') if k in os.environ}
        env['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
        for name in ('grpc_proxy','https_proxy','http_proxy','no_grpc_proxy','no_proxy','GRPC_PROXY','HTTPS_PROXY','HTTP_PROXY','NO_PROXY','NO_GRPC_PROXY','GRPC_DEFAULT_SSL_ROOTS_FILE_PATH','SSL_CERT_FILE','SSL_CERT_DIR','GRPC_DNS_RESOLVER'):
            if name not in os.environ:continue
            content=os.environ[name]
            if name.lower() in ('grpc_proxy','https_proxy','http_proxy') and urlsplit(content).username is not None:raise ValueError('proxy_credentials_not_supported')
            env[name]=content
        if live:env['OURNOTES_LOCAL_ACCOUNT_SYNC']='1'
        if offline:
            for name in ('OURNOTES_SYNC_TEST','OURNOTES_SYNC_FIXTURE','OURNOTES_SYNC_TEST_DELAY_MS'):
                if name in os.environ:env[name]=os.environ[name]
        process=subprocess.Popen([str(exe),'-I','-B',str(script)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            env=env,cwd=script.parent,creationflags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        payload=json.dumps(value,ensure_ascii=True).encode();value.clear();raw=b''
        process.stdin.write(payload);process.stdin.close();payload=b''
        messages=queue.Queue(maxsize=8)
        def reader():
            try:
                while True:
                    line=process.stdout.readline(4*1024**2+1)
                    if not line:break
                    messages.put(line)
            finally:messages.put(None)
        threading.Thread(target=reader,daemon=True).start();deadline=time.monotonic()+(120 if live or offline else 10);total=0
        while True:
            if time.monotonic()>deadline:raise ValueError('account_read_timeout')
            try:line=messages.get(timeout=.2)
            except queue.Empty:continue
            if line is None:break
            total+=len(line)
            if total>4*1024**2:raise ValueError('component_response_too_large')
            result=json.loads(line)
            if result.get('type') not in ('authProbe','authProgress','rawObservation','error'):raise ValueError('invalid_component_response')
            sys.stdout.write(json.dumps(result,ensure_ascii=True)+'\n');sys.stdout.flush()
        process.wait(3)
        return process.returncode
    except Exception:
        print(json.dumps({'type':'error','code':'component_check_failed','message':'读取组件未能启动，请检查本机安装是否完整。'},ensure_ascii=True),flush=True);return 2
    finally:
        if process and process.poll()is None:process.kill();process.wait(3)

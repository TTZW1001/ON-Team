"""Short-lived CP313 bridge. Personal login requires an explicit native request.

No web server, launcher, persistence, credentials in arguments, or SDK config redistribution.
"""
import json
import os
import time
import re
import socket
import ssl
import sys
from pathlib import Path

# -I intentionally ignores caller paths; only the shipped, reviewed bridge tools
# are added, never the user's environment or the old component's login client.
sys.path.insert(0,str(Path(__file__).resolve().parent))

LIVE_AUTH_REVIEWED=False

def once(value):
    if value.get('action')!='probe':
        # A browser-supplied consent flag cannot override protocol/authorization review.
        if not LIVE_AUTH_REVIEWED and os.environ.get('OURNOTES_LOCAL_ACCOUNT_SYNC')!='1':raise ValueError('live_authentication_not_reviewed')
        if value.get('consent')is not True:raise ValueError('explicit_one_shot_consent_required')
        return login_once(value)
    def deny(*a,**kw):raise RuntimeError('offline_probe_network_forbidden')
    socket.socket.connect=deny;socket.create_connection=deny;socket.getaddrinfo=deny
    from tools.growth_login import Profile
    path=Path(value['component'])/'sdk.xml'
    Profile.from_resources(path if path.is_file() else path.with_name('sdk.bhk.xml'))
    import grpc
    from cryptography.hazmat.primitives.asymmetric import rsa
    ssl.create_default_context();grpc.ssl_channel_credentials()
    return {'python':sys.version.split()[0],'grpc':grpc.__version__,'tlsAvailable':True,
        'liveEnabled':False,'message':'本机运行环境、渠道配置及 TLS 初始化可用，未连接游戏。'}

def login_once(value):
    """Single-attempt personal path; invoked only by the explicit native command."""
    from dataclasses import replace
    from tools.global_game_config import valid_version
    from tools.growth_login import Profile,GameClient,SdkClient
    if set(value)-{'action','component','account','password','consent','clientVersionHint'}:
        raise ValueError('unexpected_auth_fields')
    hint=value.get('clientVersionHint')
    if hint is not None and not valid_version(hint):raise ValueError('invalid_client_version')
    game=GameClient(server_id='global-hmt',version=hint)
    emit('discovering');host=game.discover()
    profile_path=Path(value['component'])/'sdk.xml'
    if not profile_path.is_file():profile_path=Path(value['component'])/'sdk.bhk.xml'
    profile=Profile.from_resources(profile_path)
    sdk=SdkClient(replace(profile,version=game.client_version,language='zh'))
    account=value.pop('account','');password=value.pop('password','')
    try:
        emit('sdk_login');identity=sdk.login(account,password)
    finally:account=password=''
    try:snapshot=game.export(identity,sdk.device_id,host,emit)
    finally:identity=None
    if not snapshot['growth']['memberCards']:
        raise ValueError('missing_current_growth')
    # No uid, device ID or session token leaves this process. The importer treats
    # this unbound observation exactly like a file; it cannot unlock writes.
    return {'snapshot':snapshot,'sourceVerified':False,'canCommit':False}

def emit(phase):
    if phase in ('discovering','sdk_login','checking_existing_account','game_login','reading_growth'):
        print(json.dumps({'type':'authProgress','phase':phase}),flush=True)

def offline_test():
    if os.environ.get('OURNOTES_SYNC_TEST')!='1':raise ValueError('offline_test_refused')
    def deny(*a,**kw):raise RuntimeError('offline_network_refused')
    socket.socket.connect=deny;socket.create_connection=deny;socket.getaddrinfo=deny
    emit('discovering');time.sleep(min(15000,max(0,int(os.environ.get('OURNOTES_SYNC_TEST_DELAY_MS','0'))))/1000)
    raw=Path(os.environ['OURNOTES_SYNC_FIXTURE']).read_bytes()
    if len(raw)>4*1024**2:raise ValueError('fixture_too_large')
    return {'snapshot':json.loads(raw),'sourceVerified':False,'canCommit':False}

def main():
    try:
        raw=sys.stdin.buffer.read(32769)
        if len(raw)>32768:raise ValueError('auth_request_too_large')
        value=json.loads(raw)
        if not isinstance(value,dict) or value.get('action') not in ('probe','login-once','offline-test'):raise ValueError('invalid_auth_action')
        if value['action']=='probe' and set(value)-{'action','component'}:raise ValueError('probe_rejects_credentials')
        result=offline_test() if value['action']=='offline-test' else once(value)
        kind='authProbe' if value['action']=='probe' else 'rawObservation'
        value.clear();raw=b''
        print(json.dumps({'type':kind,'value':result},ensure_ascii=True),flush=True)
    except Exception as e:
        reason=getattr(e,'reason',None)
        code=reason if reason in ('credentials_rejected','account_not_found','verification_required','rate_limited') else str(e) if isinstance(e,ValueError) and re.fullmatch('[a-z_0-9]{1,80}',str(e)) else 'component_check_failed'
        print(json.dumps({'type':'error','code':code,'message':'账号读取未完成'},ensure_ascii=True),flush=True);return 2
    return 0

if __name__=='__main__':raise SystemExit(main())

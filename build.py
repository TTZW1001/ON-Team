"""Windows x64 build. Run after installing locked npm and Python dependencies."""
from pathlib import Path
import hashlib, json, os, shutil, subprocess, sys
ROOT=Path(__file__).resolve().parent
os.chdir(ROOT)
os.environ.update(CARGO_BUILD_JOBS='3',CARGO_TARGET_DIR=str(ROOT/'target'))
def check():
    free=shutil.disk_usage(ROOT).free/2**30
    print(f'Free {free:.2f} GiB',flush=True)
    if free<20:raise SystemExit('Less than 20 GiB free')
def run(*args,cwd=ROOT):
    check()
    subprocess.run(args,cwd=cwd,check=True)
out=ROOT/'build'
resources=out/'resources'
resources.mkdir(parents=True,exist_ok=True)
if '--bundle-only' not in sys.argv:
    from install_component import copy_runtime
    runtime=resources/'auth-runtime'
    if runtime.exists():shutil.rmtree(runtime)
    copy_runtime(ROOT/'local-runtime',runtime)
    run('npm.cmd','--prefix','web','run','build')
    nnroot=ROOT/'third_party/nnnotes/src/nnnotes'
    source_data=[]
    for path in nnroot.rglob('*.py'):
        if 'source_salt(__file__' in path.read_text(encoding='utf-8'):
            source_data+=['--add-data',str(path)+';nnnotes/'+path.parent.relative_to(nnroot).as_posix()]
    run(sys.executable,'-m','PyInstaller','--noconfirm','--noupx','--onedir','--console','--name','ournotes-data','--paths',str(ROOT),'--paths',str(nnroot.parent),*source_data,'--add-data','../p5/component-pin.json;p5','--add-data','../adapters/reviewed-data-rules.json;adapters','--hidden-import','bisect','--exclude-module','nnnotes.source.gameapi','--exclude-module','grpc','--distpath',out/'frozen','--workpath',out/'pyinstaller','--specpath',out,ROOT/'local_app/desktop_entry.py')
    for src,name in [(out/'frozen/ournotes-data','backend'),(ROOT/'web/dist','web'),(ROOT/'licenses','licenses'),(ROOT/'p5/auth_runtime','auth')]:
        dest=resources/name
        if dest.exists():
            dest.resolve().relative_to(out.resolve())
            shutil.rmtree(dest)
        shutil.copytree(src,dest,ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile('THIRD_PARTY_NOTICES.md',resources/'licenses/THIRD_PARTY_NOTICES.md')
    shutil.copyfile('LICENSE',resources/'licenses/ON-Team-AGPL-3.0-only.txt')
for f in resources.rglob('*'):
    if f.name.lower() in {'sdk.xml','sdk.bhk.xml','account.json','preferences.json','cultivation.json','deck-data.json','metadata.json'} or (f.suffix.lower()=='.pem' and (f.name!='roots.pem' or b'PRIVATE KEY' in f.read_bytes())) or f.suffix.lower() in {'.key','.webp','.ogg','.jpg'}:
        raise SystemExit(f'Unexpected file {f.name}')
if '--stage-only' in sys.argv:sys.exit(0)
if '--repack' not in sys.argv:run('cargo','build','--release','--locked','--manifest-path','desktop/src-tauri/Cargo.toml')
run('npm.cmd','run','tauri','--','bundle','--no-binary-patching','--bundles','nsis',cwd=ROOT/'desktop')
version=json.loads(Path('desktop/src-tauri/tauri.conf.json').read_bytes())['version']
release=ROOT/'release'/('v'+version)
app=release/'ON-Team'
app.mkdir(parents=True,exist_ok=True)
if (app/'resources').exists():
    (app/'resources').resolve().relative_to(release.resolve())
    shutil.rmtree(app/'resources')
shutil.copytree(resources,app/'resources')
exe=app/'ON-Team.exe'
shutil.copyfile('target/release/ON-Team.exe',exe)
prefix=f'ON-Team-v{version}-win64'
setup=release/(prefix+'-setup.exe')
src,=Path('target/release/bundle/nsis').glob(f'*{version}*setup.exe')
shutil.copyfile(src,setup)
from zipfile import ZipFile, ZIP_DEFLATED
z=release/(prefix+'-portable.zip')
with ZipFile(z,'w',compression=ZIP_DEFLATED,strict_timestamps=False) as archive:
    archive.writestr('ON-Team/portable.flag','')
    for f in [exe,*sorted((app/'resources').rglob('*'))]:
        if f.is_file():archive.write(f,f.relative_to(release))
(release/'SHA256SUMS.txt').write_text(''.join(hashlib.sha256(f.read_bytes()).hexdigest()+'  '+f.relative_to(release).as_posix()+'\n' for f in [setup,z]))
check()

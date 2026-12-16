"""Install a separately obtained account component. No network or login."""
import argparse, json, os, shutil, tempfile
from pathlib import Path

def install(source,home):
    from p5.auth_owner import checked_runtime
    source=source.resolve()
    checked_runtime(source)
    target=home/'account-component'
    if target.exists():raise FileExistsError('已有组件，请先自行备份并移出')
    sdk=next((source/n for n in ('sdk.xml','sdk.bhk.xml') if (source/n).is_file()),None)
    if not sdk or sdk.is_symlink() or sdk.stat().st_size>1024*1024:raise ValueError('请提供合法取得的 SDK 配置')
    home.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(dir=home))
    try:
        manifest=stage/'FILES.sha256.json'
        shutil.copyfile(source/manifest.name,manifest)
        for name in json.loads(manifest.read_bytes()):
            if name.startswith('runtime/'):
                dest=stage/name
                dest.resolve().relative_to(stage.resolve())
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(source/name,dest)
        shutil.copyfile(sdk,stage/sdk.name)
        checked_runtime(stage)
        stage.rename(target)
    finally:
        if stage.exists():shutil.rmtree(stage)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('--portable',type=Path)
    args=p.parse_args()
    if args.portable and not (args.portable/'portable.flag').is_file():p.error('请选择解压后的 ON-Team 文件夹')
    home=args.portable/'data' if args.portable else Path(os.environ['LOCALAPPDATA'])/'io.github.ttzw1001.onteam'
    install(args.source,home)

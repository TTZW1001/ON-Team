from pathlib import Path
import json
from local_app.data import Catalog,ROOT,P1

def prepare():
    import shutil
    from local_app.updates import Store
    from local_app.desktop import Desktop
    if P1.resolve()!=(ROOT/'build/baseline').resolve():
        raise ValueError('Tests require the dedicated local baseline directory')
    if not (P1/'public/deck-data.json').exists() or not any((P1/'public'/n).exists() for n in ('team-builder.json','display-receipt.json')):
        import tempfile
        P1.parent.mkdir(exist_ok=True,parents=True)
        with tempfile.TemporaryDirectory(dir=P1.parent) as home:
            Desktop(home,'unused.exe').baseline(refresh=False)
    fixture=ROOT/'build/test/p29-trial/generated'
    if (fixture/'deck-data.json').exists():
        destination=ROOT/'build/test/synthetic-datasets'
        bundle=destination/Catalog(fixture).data_sha
        shutil.copytree(fixture,bundle,dirs_exist_ok=True)
        Store(destination).commit(Catalog(bundle))
    from PIL import Image
    png=ROOT/'build/test/p3b/research/members.png'
    png.parent.mkdir(parents=True,exist_ok=True)
    Image.new('RGB',(384,512),'gray').save(png)
    c=Catalog()
    members=['member-card-'+str(i) for i in sorted(c.cards['members'])[:52]]
    snaps=['support-card-'+str(i) for i in sorted(c.cards['snaps'])[:55]]
    growth={k:dict(level=10,rank=1,awake=1,skillLevel=1,gekisouSkillLevel=1) for k in members}
    growth.update({k:dict(level=10,rank=1) for k in snaps})
    growth["member-card-21"].update(rank=2,awake=4,level=60)
    data=dict(format='otonote-personal-growth',schemaVersion=1,region='global',serverId='global-hmt',
        inventory=dict(schemaVersion=1,sourceReleaseId='global-prod-remote-test-'+c.data['provenance']['master']['version']+'-0000000000000',memberCardIds=members,supportCardIds=snaps,growth=growth),
        account=dict(bandItems={str(i):2 for i in sorted(c.item_ids)[-5:]},characterRanks={str(i):3 for i in c.playable},tgwCardRank=2))
    raw=json.dumps(data).encode()
    report,_=c.prepare(raw,True)
    path=ROOT/'build/test/synthetic.json'
    path.parent.mkdir(exist_ok=True,parents=True)
    path.write_bytes(raw)
    dest=ROOT/'build/baseline/local/personal-growth.bound.json'
    dest.parent.mkdir(exist_ok=True,parents=True)
    import hashlib
    (dest.parent/'manual-facts.json').write_text(json.dumps(dict(accountSourceSha256=hashlib.sha256(raw).hexdigest(),bandItemsUnowned=sorted(c.item_ids)[:-5])))
    dest.write_text(json.dumps(report))
    (ROOT/'build/test/tmp').mkdir(exist_ok=True)

if __name__=='__main__':prepare()

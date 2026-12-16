"""Read-only provenance checks for public TGW thresholds; no authentication or commit path.

Archive identity proves which public dataset interprets points, not which dataset
an unobserved game session uses. Receipts are local audit records, not signatures.
"""
import hashlib
import json
from urllib.parse import parse_qs, urlsplit
from adapters.otonote import _pairs


def verified_tgw(catalog, raw, receipt, thresholds_type):
    if receipt.get('sha256') != hashlib.sha256(raw).hexdigest() or receipt.get('bytes') != len(raw):
        raise ValueError('TGW document digest or size mismatch')
    identity=catalog.identity
    address=urlsplit(receipt.get('url',''))
    if (address.scheme!='https' or address.netloc!='haneoka.org'
            or address.path!='/api/v1/servers/intl/tgw-card' or address.fragment
            or parse_qs(address.query)!={'release':[identity['releaseId']]}):
        raise ValueError('TGW source must be the pinned public release')
    headers={k.lower():v for k,v in receipt.get('headers',{}).items()}
    if (identity.get('server')!='intl' or headers.get('x-haneoka-release-id')!=identity['releaseId']
            or headers.get('x-haneoka-source-id')!=identity['sourceId']):
        raise ValueError('TGW release/source identity mismatch')
    entries=json.loads(raw,object_pairs_hook=_pairs)['entries']
    if not isinstance(entries,dict) or len(entries)>1000:raise ValueError('Invalid TGW entries')
    rows=[]
    for key,row in entries.items():
        if str(row.get('id'))!=key or not key.isdecimal():raise ValueError('Invalid TGW ID')
        if any(type(row.get(k)) is not int for k in ('rank','pointsRequired')):
            raise ValueError('Missing integer TGW threshold')
        rows.append({'_id':int(key),'_vipRank':row['rank'],'_point':row['pointsRequired']})
    if {(r['_id'],r['_vipRank']) for r in rows}!={(r['_id'],r['_vipRank']) for r in catalog.tables['MasterVip']}:
        raise ValueError('TGW IDs/ranks do not match the calculation dataset')
    resolver=thresholds_type(rows,'_point','_vipRank') # Upstream cumulative projection; no replacement formula.
    return resolver,{'releaseId':identity['releaseId'],'sourceId':identity['sourceId'],
        'masterVersion':catalog.sources['masterVersion'],'datasetId':catalog.data_sha,
        'documentSha256':receipt['sha256'],'count':len(rows),'rows':rows,
        'binding':'public-archive-identity','matchesLiveSource':False}


def source_readiness(snapshot,catalog,tgw_evidence):
    """Separate an interpretable public table from an unverified live snapshot.

    Existing exporter JSON does not carry a trusted Version-response or account
    witness. Self-declared source fields and complete flags never unlock writes.
    """
    source=snapshot.get('source',{})
    coverage=snapshot.get('coverage',{})
    blockers=['trusted-version-response-absent','live-master-binding-absent',
        'current-decoder-layout-unreconciled','account-identity-unverified']
    if source.get('region')!='TW/HK/MO' or source.get('serverId','global-hmt')!='global-hmt':
        blockers.append('wrong-or-unknown-region')
    if source.get('clientVersion')!=catalog.sources['clientVersion']:
        blockers.append('declared-client-differs-from-local-dataset')
    if snapshot.get('decoderProfile')!='global-android-1.0.1-25':blockers.append('unknown-decoder-profile')
    growth=snapshot.get('growth',{})
    details={}
    for name,key,known in [('memberCards','masterId',{int(k) for k in catalog.cards['members']}),
                           ('supportCards','masterId',{int(k) for k in catalog.cards['snaps']}),
                           ('bandItems','masterId',catalog.item_ids),
                           ('characterRanks','characterId',catalog.playable)]:
        rows=growth.get(name) or []
        observed={r[key] for r in rows if isinstance(r,dict) and type(r.get(key))is int}
        details[name]={'observedCount':len(observed),'unknownMasterIds':sorted(observed-known),
                       'coverageProvenComplete':False}
        if name in ('bandItems','characterRanks'):details[name]['unobservedMasterIds']=sorted(known-observed)
        if name=='bandItems':details[name]['ownershipUnknownIds']=sorted(r['masterId'] for r in rows
            if type(r.get('masterId'))is int and r.get('level')==0)
        if observed-known:blockers.append('unknown-master-ids:'+name)
    return {'canCommit':False,'canAuthenticate':False,'mode':'read-only-research',
        'declaredSource':{k:source.get(k) for k in ('region','serverId','clientVersion')},
        'publicThresholdsAvailable':tgw_evidence['datasetId']==catalog.data_sha,
        'liveSourceVerified':False,'blockers':blockers,
        'coverage':{k:coverage.get(k,'not_observed') for k in ('memberCards','supportCards','bandItems','characterRanks','tgw')},
        'coverageDetails':details,'deletionPermitted':False,'coverageProvenComplete':False}

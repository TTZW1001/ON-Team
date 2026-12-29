import pytest

from adapters.otonote import InputError
from local_app.data import Catalog


@pytest.fixture(scope='module')
def catalog():
    return Catalog()


def compare(catalog, **filters):
    params = dict(mode='free', goal='score', boost=0, eventId=3, compareSongs=True,
                  difficulty='EXPERT', budgetMs=30000, songBandId='all')
    return catalog.normalize(params | filters)


def test_whole_catalog_range_and_exceptions(catalog):
    charts = {d['scoreId']: d['level'] for s in catalog.songs for d in s['difficulties'] if d['name']=='EXPERT'}
    ids = lambda result: {row['scoreId'] for row in result['candidateSongs']}
    assert ids(compare(catalog)) == set(charts)
    assert ids(compare(catalog, maxLevel=26)) == {i for i, level in charts.items() if level <= 26}
    inside = next(i for i, level in charts.items() if level == 25)
    outside = next(i for i, level in charts.items() if level == 27)
    overrides = {str(inside): 'exclude', str(outside): 'include'}
    result = compare(catalog, minLevel=25, maxLevel=26, scoreOverrides=overrides)
    assert ids(result) == ({i for i, level in charts.items() if 25 <= level <= 26} - {inside}) | {outside}
    assert ids(compare(catalog, difficulty='HARD', scoreOverrides=overrides)) == ids(compare(catalog, difficulty='HARD'))
    song = next(s for s in catalog.songs if any(d['scoreId'] == outside for d in s['difficulties']))
    band = next(b['id'] for b in catalog.bands if b['id'] not in song['bandIds'])
    assert outside not in ids(compare(catalog, songBandId=band, scoreOverrides=overrides))
    assert not any(set(row) & {'minLevel','maxLevel','songBandId','scoreOverrides'} for row in result['candidateSongs'])


@pytest.mark.parametrize('filters', [
    dict(minLevel=27,maxLevel=26), dict(minLevel=True), dict(maxLevel=-1),
    dict(scoreOverrides={'abc':'include'}), dict(scoreOverrides={'10000103':'wrong'}),
    dict(minLevel=999), dict(mode='challenge',maxLevel=26),
])
def test_invalid_or_empty_filter(catalog, filters):
    with pytest.raises(InputError):
        compare(catalog, **filters)

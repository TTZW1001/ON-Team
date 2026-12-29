"""Historical replay cases require optional, unshipped fixtures."""
from pathlib import Path
import pytest

FIXTURES = Path(__file__).resolve().parents[1] / 'build/test'
TRIAL = 'p29-trial/generated/deck-data.json'
LOGIN = 'research/growth-exporter/synthetic-exclusive-output.json'
CLIENT = 'p5-client110/music-build.json.receipt.json'
HISTORY = 'p3/research/current/team-builder.json'
REPLAY = {
    'test_arena': [CLIENT],
    'test_auto_update': [CLIENT, LOGIN],
    'test_daily': [CLIENT],
    'test_client110': [CLIENT, LOGIN],
    'test_data_refresh': ['p5-data-refresh/deck-data.json', LOGIN],
    'test_content_extensions': ['p8-arena-auto/generated/deck-data.json'],
    'test_future_compatibility': [TRIAL],
    'test_reviewed_import': [HISTORY],
    'test_unlimited_live': [TRIAL],
    'test_update_repair': [CLIENT, 'p5-update-repair/public/receipts.json'],
    'test_raw_growth_import': [LOGIN, TRIAL],
    'test_raw_welcome': [LOGIN],
}

def pytest_collection_modifyitems(items):
    for item in items:
        module=item.path.stem
        required=REPLAY.get(module, [])
        if module == 'test_unlimited_live' and item.cls.__name__ == 'SongScheduleTests':
            required = []
        if module=='test_p5' and item.name.startswith('test_pinned_decoders'):
            required=['research/growth-exporter/windows-alpha3/ournotes-growth-windows-x64/tools/growth_levels.py']
        if module=='test_p3_updates' and item.name=='test_actual_public_update_and_alias_evidence':
            required=[HISTORY]
        if module=='test_public_builder' and not item.name.startswith(('test_receipts','test_cancel')):
            required=[TRIAL] if item.name.startswith('test_git_projection') else ['p7-data/generated/deck-data.json','p5-update-repair/public/deck-data.json']
        if module=='test_cultivation_compatibility' and item.name.startswith('test_local_failures'):
            required=[TRIAL]
        for relative in required:
            if not (FIXTURES/relative).is_file():
                item.add_marker(pytest.mark.skip(reason='Missing replay fixture '+relative))
                break

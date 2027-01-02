import json
from pathlib import Path


def test_precision_query_catalog_is_valid_and_has_unique_expected_ids():
    path = Path(__file__).resolve().parents[1] / 'config' / 'queries.json'
    queries = json.loads(path.read_text(encoding='utf-8'))
    expected = [
        'D01', 'D02', 'D03', 'D04', 'G01', 'G02', 'C01', 'C02',
        'W01', 'W02', 'W03', 'GR01', 'GR02',
    ]
    assert [item['id'] for item in queries] == expected
    assert len({item['id'] for item in queries}) == len(queries)
    assert all(item.get('query', '').strip() for item in queries)


def test_direct_hiring_clusters_have_global_negative_exclusions():
    queries = json.loads((Path(__file__).resolve().parents[1] / 'config' / 'queries.json').read_text())
    negatives = [
        '-"I\'m an editor"', '-"my editing services"', '-"books are open"',
        '-"offer editing"', '-"free swap"',
    ]
    direct = [item for item in queries if item['id'] in {'D01', 'D02', 'D03', 'D04'}]
    assert len(direct) == 4
    for item in direct:
        for negative in negatives:
            assert negative in item['query']


def test_platform_queries_use_corrected_post_and_google_document_anchors():
    queries = json.loads((Path(__file__).resolve().parents[1] / 'config' / 'queries.json').read_text())
    by_id = {item['id']: item['query'] for item in queries}
    assert 'docs.google.com/document' in by_id['G01']
    assert 'forms.gle' in by_id['G02']
    assert 'site:reddit.com' in by_id['W03']
    assert 'site:goodreads.com/topic/show' in by_id['GR01']
    assert 'site:goodreads.com/topic/show' in by_id['GR02']
    assert 'site:https://' not in ' '.join(by_id.values())

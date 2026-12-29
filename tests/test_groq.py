import json
import httpx
import pytest
from leadfinder.qualify import GroqQualifier, GeminiQualifier, build_qualifier
from leadfinder.config import Settings


def _result(candidate_id='single', intent='explicit_request'):
    return {
        'candidate_id': candidate_id,
        'service_match': 'Beta Reading',
        'intent': intent,
        'summary': 'The author requests paid beta reading.',
        'score_breakdown': {
            'explicit_buying_intent': 28,
            'service_fit': 24,
            'problem_specificity': 13,
            'willingness_to_pay': 12,
            'readiness_urgency': 5,
            'target_market_fit': 4,
        },
        'evidence_quotes': {
            'buying_intent': 'paid beta reader',
            'service_fit': 'beta reader',
            'problem_specificity': "my novel's middle is dragging",
            'willingness_to_pay': 'I can pay $300',
            'readiness_urgency': 'publish next month',
            'author_location': 'I am based in Canada',
        },
        'confidence': 0.91,
    }


def test_groq_sends_one_structured_request_for_batch_and_maps_candidate_ids():
    def handler(request):
        assert request.url.host == 'api.groq.com'
        assert request.headers['Authorization'] == 'Bearer groq-test'
        payload = json.loads(request.content)
        assert payload['model'] == 'openai/gpt-oss-20b'
        assert payload['response_format']['type'] == 'json_schema'
        assert payload['response_format']['json_schema']['strict'] is True
        assert 'Candidate A' in payload['messages'][1]['content']
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps({
        'results': [_result('job-1'), _result('job-2')]
        })}}]})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    qualifier = GroqQualifier('groq-test', client=client)
    result = qualifier.qualify_batch([
        {'candidate_id': 'job-1', 'post_text': "Candidate A is seeking a paid beta reader because my novel's middle is dragging; I can pay $300; I am based in Canada and plan to publish next month."},
        {'candidate_id': 'job-2', 'post_text': "Candidate B is seeking a paid beta reader because my novel's middle is dragging; I can pay $300; I am based in Canada and plan to publish next month."},
    ])
    assert set(result) == {'job-1', 'job-2'}
    assert result['job-1']['service_match'] == 'Beta Reading'
    assert result['job-1']['score'] == 100
    assert result['job-1']['score_breakdown']['service_fit'] == 25
    assert result['job-1']['confidence'] == 0.91
    assert 'paid beta reader' in result['job-1']['evidence']


def test_groq_single_candidate_compatibility_and_free_exchange_cap():
    row = _result('single', intent='free_exchange')
    row['score_breakdown'] = {
        'explicit_buying_intent': 25, 'service_fit': 25, 'problem_specificity': 15,
        'willingness_to_pay': 15, 'readiness_urgency': 10, 'target_market_fit': 5,
    }
    def handler(request):
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps({'results': [row]})}}]})
    result = GroqQualifier('key', client=httpx.Client(transport=httpx.MockTransport(handler))).qualify('Free beta reader swap for my novel.')
    assert result['score'] <= 35
    assert result['score_breakdown']['explicit_buying_intent'] == 0
    assert result['score_breakdown']['willingness_to_pay'] == 0


def test_groq_requires_key():
    with pytest.raises(RuntimeError, match='GROQ_API_KEY'):
        GroqQualifier('').qualify('Looking for a beta reader.')


def test_gemini_uses_native_structured_output_and_maps_candidate_ids():
    def handler(request):
        assert request.url.host == 'generativelanguage.googleapis.com'
        assert request.headers['x-goog-api-key'] == 'gemini-test'
        payload = json.loads(request.content)
        assert payload['generationConfig']['responseMimeType'] == 'application/json'
        assert payload['generationConfig']['responseSchema']['properties']['results']['type'] == 'array'
        return httpx.Response(200, json={'candidates': [{'content': {'parts': [
            {'text': json.dumps({'results': [_result('42')]})}
        ]}}]})
    qualifier = GeminiQualifier('gemini-test', client=httpx.Client(transport=httpx.MockTransport(handler)))
    results = qualifier.qualify_batch([{'candidate_id': '42', 'post_text': "Seeking a paid beta reader because my novel's middle is dragging; I can pay $300; I am based in Canada and plan to publish next month."}])
    assert results['42']['score'] == 100


def test_gemini_requires_key():
    with pytest.raises(RuntimeError, match='GEMINI_API_KEY'):
        GeminiQualifier('').qualify('Looking for a beta reader.')


def test_build_qualifier_selects_configured_provider():
    assert isinstance(build_qualifier(Settings(ai_provider='groq', groq_api_key='key')), GroqQualifier)
    assert isinstance(build_qualifier(Settings(ai_provider='gemini', gemini_api_key='key')), GeminiQualifier)


def test_batch_result_parser_ignores_unknown_ids_and_does_not_assign_them_to_known_candidates():
    from leadfinder.qualify import _parse_results
    parsed = _parse_results({'results': [_result('not-a-real-job')]}, [
        {'candidate_id': 'expected-1', 'post_text': 'First post'},
        {'candidate_id': 'expected-2', 'post_text': 'Second post'},
    ])
    assert parsed == {}

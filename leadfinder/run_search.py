"""Execute one discovery cycle and persist eligible candidates for AI analysis."""
import json
import logging
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .config import settings
from .search import build_search_provider
from .verify import verify_public_post
from .filters import evaluate_hard_filters
from .qualify import validate_provider_config
from .db import LeadDB

logger = logging.getLogger(__name__)


def _load_queries():
    path = Path('config/queries.json')
    if not path.exists():
        path = Path(__file__).resolve().parent.parent / 'config' / 'queries.json'
    return json.loads(path.read_text(encoding='utf-8'))


def run(query_ids=None, countries=None, trigger='manual'):
    """Run discovery with optional operator-selected queries and countries.

    A SQLite discovery lease serializes scheduled, dashboard-triggered and CLI runs.
    """
    all_queries = _load_queries()
    query_limit = max(1, settings.search_query_limit)
    if query_ids is not None:
        requested = set(query_ids)
        unknown = requested - {item['id'] for item in all_queries}
        if unknown:
            raise ValueError(f'Unknown query IDs: {", ".join(sorted(unknown))}')
        if len(requested) > query_limit:
            raise ValueError(f'At most {query_limit} queries may be run at once (SEARCH_QUERY_LIMIT).')
        queries = [item for item in all_queries if item['id'] in requested]
    else:
        # Preserve the established scheduled-search behaviour: the first N
        # configured queries run automatically, where N is SEARCH_QUERY_LIMIT.
        queries = all_queries[:query_limit]
    search_countries = tuple(countries) if countries is not None else (
        settings.search_countries or (settings.search_country,)
    )
    allowed_countries = set(settings.search_countries or (settings.search_country,))
    invalid_countries = set(search_countries) - allowed_countries
    if invalid_countries:
        raise ValueError(f'Unsupported search countries: {", ".join(sorted(invalid_countries))}')
    if not queries:
        raise ValueError('At least one search query must be selected')
    if not search_countries:
        raise ValueError('At least one search country must be selected')

    validate_provider_config(settings)
    db = LeadDB(settings.database_path)
    owner = str(uuid.uuid4())
    lock_enabled = hasattr(db, 'acquire_discovery_lock')
    if lock_enabled and not db.acquire_discovery_lock(owner):
        logger.warning('Discovery skipped because another discovery run holds the lock')
        if hasattr(db, 'close'):
            db.close()
        return {'lock_busy': True, 'trigger': trigger}

    run_id = None
    totals = {
        'discovered': 0,
        'passed': 0,
        'rejected': 0,
        'pending': 0,
        'qualified': 0,
        'queued': 0,
        'countries_searched': 0,
        'duplicates': 0,
        'qualification_errors': 0,
    }
    now = datetime.now(timezone.utc)
    seen = set()
    try:
        if hasattr(db, 'start_discovery_run'):
            run_id = db.start_discovery_run(
                trigger, [item['id'] for item in queries], list(search_countries)
            )
        for country in search_countries:
            search = build_search_provider(settings, country=country)
            totals['countries_searched'] += 1

            for query_template in queries:
                if hasattr(db, 'get_process_heartbeat'):
                    heartbeat = db.get_process_heartbeat('scheduler')
                    if heartbeat:
                        seen_at = datetime.fromisoformat(heartbeat['last_seen_at'].replace('Z', '+00:00'))
                        if seen_at.tzinfo is None:
                            seen_at = seen_at.replace(tzinfo=timezone.utc)
                        if (datetime.now(timezone.utc) - seen_at.astimezone(timezone.utc)).total_seconds() <= getattr(settings, 'scheduler_heartbeat_stale_seconds', 300):
                            db.update_process_heartbeat(
                                'scheduler', heartbeat['instance_id'], heartbeat['started_at'],
                                {'phase': 'discovery', 'trigger': trigger}, datetime.now(timezone.utc),
                            )
                search_executed_at = datetime.now(timezone.utc)
                cutoff = (search_executed_at.date() - timedelta(days=settings.max_post_age_days)).isoformat()
                tomorrow = (search_executed_at.date() + timedelta(days=1)).isoformat()
                search_query = query_template['query'] + f' after:{cutoff} before:{tomorrow}'
                candidates = search.search(search_query, query_template['id'], settings.search_results_per_query)

                for candidate in candidates:
                    candidate.source_country = candidate.source_country or country
                    candidate.search_query = search_query
                    candidate.search_provider = settings.search_provider.lower()
                    candidate.search_executed_at = search_executed_at.isoformat()
                    candidate.search_date_filter_start = cutoff
                    candidate.search_date_filter_end = tomorrow

                    canonical = candidate.url.split('?')[0].rstrip('/')
                    if canonical in seen:
                        totals['duplicates'] += 1
                        continue
                    seen.add(canonical)
                    totals['discovered'] += 1

                    verification = verify_public_post(candidate)
                    verification = evaluate_hard_filters(
                        verification, now, settings.max_post_age_days, candidate=candidate,
                    )

                    if verification.status == 'PASS':
                        totals['passed'] += 1
                    elif verification.status == 'REJECT':
                        totals['rejected'] += 1
                    else:
                        totals['pending'] += 1

                    db.upsert(candidate, verification, None, now)
                    if verification.status == 'PASS':
                        if db.enqueue_qualification(candidate.url, verification.post_text, now):
                            totals['queued'] += 1

        queue_status = db.qualification_queue_status()
        totals['queue_remaining'] = queue_status['queued'] + queue_status['processing']
        totals['trigger'] = trigger
        if run_id is not None:
            db.finish_discovery_run(run_id, True, totals)
        logger.info('Discovery cycle complete: %s', totals)
        return totals
    except Exception as exc:
        if run_id is not None:
            db.finish_discovery_run(run_id, False, error=exc)
        logger.exception('Discovery cycle failed')
        raise
    finally:
        if lock_enabled:
            db.release_discovery_lock(owner)
        if hasattr(db, 'close'):
            db.close()


if __name__ == '__main__':
    print(run())

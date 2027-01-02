"""FastAPI API and authenticated operator dashboard."""
from __future__ import annotations

import hmac
import json
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import settings
from .db import LeadDB
from .qualify import QUALIFICATION_PROMPT_VERSION

app = FastAPI(title='Second Pair Editorial Lead Finder', version=__version__)
STATIC_DIR = Path(__file__).resolve().parent / 'static'
app.mount('/static', StaticFiles(directory=str(STATIC_DIR)), name='static')


class SearchCommand(BaseModel):
    query_ids: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)


def require_admin(x_admin_token: str | None = Header(default=None, alias='X-Admin-Token')):
    configured = settings.dashboard_api_token.strip()
    if not configured:
        raise HTTPException(
            status_code=503,
            detail='Dashboard is not configured. Set DASHBOARD_API_TOKEN in the server environment.',
        )
    if not x_admin_token or not hmac.compare_digest(x_admin_token, configured):
        raise HTTPException(status_code=401, detail='Invalid or missing dashboard access token.')
    return True


def _database():
    return LeadDB(settings.database_path)


def _load_query_templates():
    path = Path('config/queries.json')
    if not path.exists():
        path = Path(__file__).resolve().parent.parent / 'config' / 'queries.json'
    try:
        values = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f'Could not read search query configuration: {exc}')
    if not isinstance(values, list) or not all(isinstance(item, dict) and item.get('id') and item.get('query') for item in values):
        raise HTTPException(status_code=500, detail='Search query configuration must be a list of objects with id and query fields.')
    return values


def _next_search_time(now=None):
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    possible = []
    for day_offset in (0, 1):
        date = (current + timedelta(days=day_offset)).date()
        for value in settings.search_schedule_utc:
            hour, minute = (int(part) for part in value.split(':', 1))
            slot = datetime.combine(date, time(hour, minute), tzinfo=timezone.utc)
            if slot > current:
                possible.append(slot)
    return min(possible).isoformat() if possible else None


@app.get('/')
def dashboard():
    return FileResponse(STATIC_DIR / 'index.html')


@app.get('/health')
def health():
    return {
        'status': 'ok',
        'version': __version__,
        'mode': 'public-posts-only',
        'max_age_days': settings.max_post_age_days,
        'eligibility_filters': ['public_access', 'publication_date'],
        'search_countries': list(settings.search_countries),
        'search_provider': settings.search_provider,
        'ai_provider': settings.ai_provider,
        'qualification_policy_version': QUALIFICATION_PROMPT_VERSION,
        'ai_min_confidence': getattr(settings, 'ai_min_confidence', 0.65),
        'search_schedule_utc': list(settings.search_schedule_utc),
        'ai_batch_size': settings.ai_batch_size,
        'ai_batch_interval_minutes': settings.ai_batch_interval_minutes,
    }


@app.get('/leads', dependencies=[Depends(require_admin)])
def leads(limit: int = 100):
    database = _database()
    try:
        return database.list_leads(max(1, min(limit, 500)))
    finally:
        database.close()


@app.get('/queue', dependencies=[Depends(require_admin)])
def qualification_queue():
    database = _database()
    try:
        return database.qualification_queue_status()
    finally:
        database.close()


@app.get('/admin/overview', dependencies=[Depends(require_admin)])
def admin_overview():
    database = _database()
    try:
        now = datetime.now(timezone.utc)
        heartbeat = database.get_process_heartbeat('scheduler')
        heartbeat_age = None
        scheduler_online = False
        if heartbeat:
            try:
                seen = datetime.fromisoformat(heartbeat['last_seen_at'].replace('Z', '+00:00'))
                if seen.tzinfo is None:
                    seen = seen.replace(tzinfo=timezone.utc)
                heartbeat_age = max(0, int((now - seen.astimezone(timezone.utc)).total_seconds()))
                scheduler_online = heartbeat_age <= settings.scheduler_heartbeat_stale_seconds
            except (TypeError, ValueError):
                pass

        lead_counts = {row['status']: row['count'] for row in database.conn.execute(
            'SELECT status,COUNT(*) AS count FROM leads GROUP BY status'
        )}
        qualified_count = database.conn.execute(
            "SELECT COUNT(*) AS count FROM leads WHERE qualification_classification='qualified_lead'"
        ).fetchone()['count']
        potential_count = database.conn.execute(
            "SELECT COUNT(*) AS count FROM leads WHERE qualification_classification='potential_client'"
        ).fetchone()['count']
        diagnostic_count = database.conn.execute(
            "SELECT COUNT(*) AS count FROM leads WHERE qualification_classification='diagnostic_opportunity'"
        ).fetchone()['count']
        review_count = database.conn.execute(
            'SELECT COUNT(*) AS count FROM leads WHERE qualification_review_required=1'
        ).fetchone()['count']
        notified_count = database.conn.execute(
            'SELECT COUNT(*) AS count FROM leads WHERE notified_at IS NOT NULL'
        ).fetchone()['count']
        latest_runs = database.list_discovery_runs(1)
        latest_requests = database.list_operator_requests(5)
        return {
            'version': __version__,
            'now_utc': now.isoformat(),
            'scheduler': {
                'online': scheduler_online,
                'last_seen_at': heartbeat.get('last_seen_at') if heartbeat else None,
                'heartbeat_age_seconds': heartbeat_age,
                'started_at': heartbeat.get('started_at') if heartbeat else None,
            },
            'discovery': {
                'schedule_utc': list(settings.search_schedule_utc),
                'next_search_utc': _next_search_time(now),
                'last_run': latest_runs[0] if latest_runs else None,
            },
            'qualification': {
                'provider': settings.ai_provider,
                'model': settings.gemini_model if settings.ai_provider == 'gemini' else (
                    settings.groq_model if settings.ai_provider == 'groq' else 'rules'
                ),
                'batch_size': settings.ai_batch_size,
                'interval_minutes': settings.ai_batch_interval_minutes,
                'paused': database.get_operational_setting('qualification_paused', 'false') == 'true',
                'queue': database.qualification_queue_status(),
            },
            'leads': {
                'total': sum(lead_counts.values()),
                'passed': lead_counts.get('PASS', 0),
                'pending': lead_counts.get('PENDING', 0),
                'rejected': lead_counts.get('REJECT', 0),
                'qualified': qualified_count,
                'potential_clients': potential_count,
                'diagnostic_opportunities': diagnostic_count,
                'review_required': review_count,
                'notifications_sent': notified_count,
            },
            'recent_requests': latest_requests,
        }
    finally:
        database.close()


@app.get('/admin/queries', dependencies=[Depends(require_admin)])
def admin_queries():
    queries = _load_query_templates()
    query_limit = max(1, settings.search_query_limit)
    return {
        'queries': queries,
        'countries': list(settings.search_countries or (settings.search_country,)),
        'default_query_limit': query_limit,
        'max_queries_per_run': query_limit,
        'default_query_ids': [item['id'] for item in queries[:query_limit]],
    }


@app.post('/admin/search', dependencies=[Depends(require_admin)])
def request_search(command: SearchCommand):
    queries = _load_query_templates()
    query_limit = max(1, settings.search_query_limit)
    available_ids = {item['id'] for item in queries}
    query_ids = list(dict.fromkeys(item.strip() for item in command.query_ids if item.strip()))
    if not query_ids:
        query_ids = [item['id'] for item in queries[:query_limit]]
    unknown = set(query_ids) - available_ids
    if unknown:
        raise HTTPException(status_code=422, detail=f'Unknown query IDs: {", ".join(sorted(unknown))}')
    if len(query_ids) > query_limit:
        raise HTTPException(status_code=422, detail=f'At most {query_limit} queries may be selected per run (SEARCH_QUERY_LIMIT).')
    allowed_countries = set(settings.search_countries or (settings.search_country,))
    default_countries = list(settings.search_countries or (settings.search_country,))
    countries = [item.strip().lower() for item in command.countries if item.strip()] if command.countries else default_countries
    invalid_countries = set(countries) - allowed_countries
    if invalid_countries:
        raise HTTPException(status_code=422, detail=f'Unsupported search countries: {", ".join(sorted(invalid_countries))}')
    if not query_ids or not countries:
        raise HTTPException(status_code=422, detail='Select at least one query and one country.')

    database = _database()
    try:
        request_id = database.enqueue_operator_request(
            'SEARCH', {'query_ids': list(dict.fromkeys(query_ids)), 'countries': list(dict.fromkeys(countries))}
        )
        return {'request_id': request_id, 'status': 'QUEUED', 'message': 'Manual search queued. The scheduler will execute it.'}
    finally:
        database.close()


@app.post('/admin/queue/process', dependencies=[Depends(require_admin)])
def request_queue_batch():
    database = _database()
    try:
        request_id = database.enqueue_operator_request('PROCESS_BATCH', {})
        return {'request_id': request_id, 'status': 'QUEUED', 'message': 'One manual qualification batch queued.'}
    finally:
        database.close()


@app.post('/admin/qualification/pause', dependencies=[Depends(require_admin)])
def pause_qualification():
    database = _database()
    try:
        database.set_operational_setting('qualification_paused', 'true')
        database.record_activity('WARNING', 'qualification.paused', 'Automatic qualification paused from dashboard')
        database.conn.commit()
        return {'paused': True}
    finally:
        database.close()


@app.post('/admin/qualification/resume', dependencies=[Depends(require_admin)])
def resume_qualification():
    database = _database()
    try:
        database.set_operational_setting('qualification_paused', 'false')
        database.record_activity('INFO', 'qualification.resumed', 'Automatic qualification resumed from dashboard')
        database.conn.commit()
        return {'paused': False}
    finally:
        database.close()


@app.get('/admin/jobs', dependencies=[Depends(require_admin)])
def admin_jobs(status: str = Query(default='FAILED'), limit: int = 50):
    database = _database()
    try:
        if status.upper() == 'FAILED':
            return {'jobs': database.list_failed_jobs(limit)}
        return {'jobs': []}
    finally:
        database.close()


@app.post('/admin/jobs/{job_id}/retry', dependencies=[Depends(require_admin)])
def retry_job(job_id: int):
    database = _database()
    try:
        if not database.retry_failed_job(job_id):
            raise HTTPException(status_code=409, detail='Job is not retryable. It must be FAILED and still contain an eligible candidate.')
        return {'job_id': job_id, 'status': 'QUEUED'}
    finally:
        database.close()


@app.get('/admin/leads', dependencies=[Depends(require_admin)])
def admin_leads(
    limit: int = Query(default=25, ge=1, le=25),
    offset: int = Query(default=0, ge=0),
    status: str | None = None,
    min_score: int | None = None,
    q: str | None = None,
):
    database = _database()
    try:
        leads = database.list_admin_leads(limit, offset, status, min_score, q)
        total = database.count_admin_leads(status, min_score, q)
        return {
            'leads': leads,
            'total': total,
            'limit': limit,
            'offset': offset,
        }
    finally:
        database.close()


@app.post('/admin/leads/requalify-zero-scores', dependencies=[Depends(require_admin)])
def requalify_zero_score_leads():
    database = _database()
    try:
        queued = database.requeue_zero_score_qualifications(limit=500)
        return {
            'queued': queued,
            'limit': 500,
            'message': (
                f'{queued} completed zero-score reviews queued for re-evaluation.'
                if queued else 'No eligible completed zero-score reviews were found.'
            ),
        }
    finally:
        database.close()


@app.get('/admin/activity', dependencies=[Depends(require_admin)])
def admin_activity(limit: int = 50):
    database = _database()
    try:
        return {'activity': database.list_activity(limit)}
    finally:
        database.close()


@app.get('/admin/runs', dependencies=[Depends(require_admin)])
def admin_runs(limit: int = 20):
    database = _database()
    try:
        return {
            'discovery_runs': database.list_discovery_runs(limit),
            'operator_requests': database.list_operator_requests(limit),
        }
    finally:
        database.close()


@app.get('/admin/requests/{request_id}', dependencies=[Depends(require_admin)])
def admin_request(request_id: int):
    database = _database()
    try:
        value = database.get_operator_request(request_id)
        if value is None:
            raise HTTPException(status_code=404, detail='Operator request not found.')
        return value
    finally:
        database.close()

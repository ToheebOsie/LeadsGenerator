"""Persistent, single-flight batch qualification worker."""
from __future__ import annotations

import logging
import uuid
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

from .config import settings
from .db import LeadDB
from .qualify import (
    QUALIFICATION_PROMPT_VERSION,
    build_qualifier,
    normalise_qualification,
    validate_provider_config,
)
from .telegram import TelegramNotifier

logger = logging.getLogger(__name__)


def _age_days(now, value):
    if not value:
        return None
    try:
        post_date = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    if post_date.tzinfo is None:
        post_date = post_date.replace(tzinfo=timezone.utc)
    current = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return (current.astimezone(timezone.utc) - post_date.astimezone(timezone.utc)).days


def _retry_after_seconds(error):
    response = getattr(error, 'response', None)
    if response is not None:
        value = response.headers.get('retry-after')
        if value:
            try:
                return max(1, int(float(value)))
            except (ValueError, TypeError):
                try:
                    retry_at = parsedate_to_datetime(value)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    return max(1, int((retry_at - datetime.now(timezone.utc)).total_seconds()))
                except (TypeError, ValueError, OverflowError):
                    pass
    return None


def _configured_telegram_chat_ids():
    configured = getattr(settings, 'telegram_chat_ids', ())
    if configured:
        from .telegram import normalize_chat_ids
        return normalize_chat_ids(configured)
    # Preserve tests and older integrations that supply only telegram_chat_id.
    from .telegram import normalize_chat_ids
    return normalize_chat_ids(getattr(settings, 'telegram_chat_id', ''))


def _telegram_failure_summary(error):
    detail = f'{type(error).__name__}: {error}'
    token = getattr(settings, 'telegram_bot_token', '')
    if token:
        detail = detail.replace(token, '[redacted]')
    return detail[:1000]


def _notify_pending(db, notifier, now):
    sent = 0
    chat_ids = _configured_telegram_chat_ids()
    if not settings.telegram_bot_token or not chat_ids:
        return sent
    supports_recipient_delivery = callable(getattr(notifier, 'send_lead_to', None))

    for lead in db.list_pending_notifications(settings.min_lead_score):
        payload = {
            'url': lead['post_url'],
            'score': lead['lead_score'],
            'service_match': lead['service_match'],
            'intent': lead['intent'],
            'summary': lead['summary'],
            'age_days': _age_days(now, lead['post_date']),
            'date_confidence': lead.get('date_confidence'),
            'date_eligibility_basis': lead.get('date_eligibility_basis'),
            'search_date_filter_start': lead.get('search_date_filter_start'),
            'search_date_filter_end': lead.get('search_date_filter_end'),
            'qualification_classification': lead.get('qualification_classification'),
            'outreach_pathways': lead.get('outreach_pathways', {}),
            'recommended_action': lead.get('recommended_action'),
        }

        if supports_recipient_delivery and hasattr(db, 'list_telegram_delivered_recipients'):
            delivered = db.list_telegram_delivered_recipients(lead['post_url'])
            for chat_id in chat_ids:
                if chat_id in delivered:
                    continue
                if hasattr(db, 'telegram_retry_due') and not db.telegram_retry_due(lead['post_url'], chat_id, now):
                    continue
                try:
                    if notifier.send_lead_to(chat_id, payload):
                        db.mark_telegram_delivery(lead['post_url'], chat_id, now)
                        delivered.add(chat_id)
                    else:
                        db.record_telegram_delivery_failure(
                            lead['post_url'], chat_id, 'Telegram sender returned false', now
                        )
                except Exception as exc:
                    db.record_telegram_delivery_failure(
                        lead['post_url'], chat_id, _telegram_failure_summary(exc), now
                    )
                    # Keep trying other recipients; only this recipient is retried later.
                    logger.warning(
                        'Telegram notification failed for lead %s and configured recipient (%s)',
                        lead['post_url'], type(exc).__name__,
                    )
            if all(chat_id in delivered for chat_id in chat_ids):
                db.mark_notified(lead['post_url'], now)
                sent += 1
        else:
            # Compatibility path for injected notifiers that implement the old
            # send_lead(lead) interface rather than per-recipient delivery.
            try:
                if notifier.send_lead(payload):
                    db.mark_notified(lead['post_url'], now)
                    sent += 1
            except Exception as exc:
                logger.warning(
                    'Telegram notification failed for lead %s (%s)',
                    lead['post_url'], type(exc).__name__,
                )
    return sent


def process_qualification_batch(db=None, qualifier=None, notifier=None, now=None, force=False):
    """Process at most AI_BATCH_SIZE jobs with exactly one provider request.

    Automatic processing respects the persisted dashboard pause switch. An operator's
    explicit one-batch command may pass force=True to run while the automatic worker is paused.
    """
    current = now or datetime.now(timezone.utc)
    owns_database = db is None
    database = db or LeadDB(settings.database_path)
    telegram = notifier or TelegramNotifier(settings.telegram_bot_token, _configured_telegram_chat_ids())
    if not force and hasattr(database, 'get_operational_setting') and database.get_operational_setting('qualification_paused', 'false') == 'true':
        try:
            sent = _notify_pending(database, telegram, current)
            return {'claimed': 0, 'completed': 0, 'retried': 0, 'failed': 0, 'notifications_sent': sent, 'lock_busy': False, 'paused': True}
        finally:
            if owns_database:
                database.close()
    try:
        validate_provider_config(settings)
        provider = qualifier or build_qualifier(settings)
    except Exception:
        if owns_database:
            database.close()
        raise
    owner = str(uuid.uuid4())

    if not database.acquire_qualification_worker_lock(
        owner, current, settings.ai_worker_lock_seconds
    ):
        if owns_database:
            database.close()
        return {'claimed': 0, 'completed': 0, 'retried': 0, 'failed': 0, 'notifications_sent': 0, 'lock_busy': True}

    totals = {'claimed': 0, 'completed': 0, 'retried': 0, 'failed': 0, 'notifications_sent': 0, 'lock_busy': False}
    try:
        jobs = database.claim_qualification_batch(
            settings.ai_batch_size, current, settings.ai_worker_lock_seconds,
            max_attempts=settings.ai_max_attempts,
        )
        totals['claimed'] = len(jobs)
        if jobs:
            batch = [
                {'candidate_id': str(job['id']), 'post_text': job['post_text']}
                for job in jobs
            ]
            try:
                results = provider.qualify_batch(batch)
                if not isinstance(results, dict):
                    raise ValueError('Qualification provider returned an invalid batch result')
            except Exception as exc:
                retry_after = _retry_after_seconds(exc)
                for job in jobs:
                    exponential = settings.ai_retry_base_seconds * (2 ** max(0, job['attempt_count'] - 1))
                    delay = max(settings.ai_batch_interval_minutes * 60, retry_after or exponential)
                    database.fail_qualification_jobs(
                        [job['id']], exc, settings.ai_max_attempts, delay, current
                    )
                    if job['attempt_count'] >= settings.ai_max_attempts:
                        totals['failed'] += 1
                    else:
                        totals['retried'] += 1
                logger.exception('AI batch qualification failed for %d candidates', len(jobs))
            else:
                for job in jobs:
                    result = results.get(str(job['id']))
                    if not isinstance(result, dict):
                        error = f'AI batch response omitted candidate_id {job["id"]}'
                        delay = max(
                            settings.ai_batch_interval_minutes * 60,
                            settings.ai_retry_base_seconds * (2 ** max(0, job['attempt_count'] - 1)),
                        )
                        database.fail_qualification_jobs(
                            [job['id']], error, settings.ai_max_attempts, delay, current
                        )
                        if job['attempt_count'] >= settings.ai_max_attempts:
                            totals['failed'] += 1
                        else:
                            totals['retried'] += 1
                        continue
                    try:
                        # Re-apply the local qualification policy at the worker
                        # boundary. Provider adapters and injected implementations
                        # are both untrusted; no provider-supplied score or boolean
                        # may bypass quote checks and commercial-intent safeguards.
                        normalized = normalise_qualification(
                            result,
                            job['post_text'],
                            min_confidence=getattr(settings, 'ai_min_confidence', 0.65),
                            min_score=settings.min_lead_score,
                            source_url=job['post_url'],
                            outreach_context=job.get('outreach_context', ''),
                        )
                        provider_name = str(getattr(settings, 'ai_provider', 'unknown')).lower()
                        if provider_name == 'gemini':
                            model_name = getattr(settings, 'gemini_model', '')
                        elif provider_name == 'groq':
                            model_name = getattr(settings, 'groq_model', '')
                        else:
                            model_name = 'rules'
                        normalized['qualification_provider'] = provider_name
                        normalized['qualification_model'] = model_name
                        normalized['qualification_prompt_version'] = QUALIFICATION_PROMPT_VERSION
                        database.save_qualification(job['post_url'], normalized)
                        database.complete_qualification_job(job['id'], current)
                        totals['completed'] += 1
                    except Exception as exc:
                        logger.exception('Could not persist qualification for %s', job['post_url'])
                        database.fail_qualification_jobs(
                            [job['id']], exc, settings.ai_max_attempts,
                            settings.ai_retry_base_seconds, current,
                        )
                        if job['attempt_count'] >= settings.ai_max_attempts:
                            totals['failed'] += 1
                        else:
                            totals['retried'] += 1

        totals['notifications_sent'] = _notify_pending(database, telegram, current)
        if hasattr(database, 'record_activity'):
            database.record_activity(
                'WARNING' if totals['failed'] or totals['retried'] else 'INFO',
                'qualification.batch_completed', 'Qualification worker cycle finished', totals, now=current,
            )
            database.conn.commit()
        logger.info('Qualification worker cycle: %s', totals)
        return totals
    finally:
        database.release_qualification_worker_lock(owner)
        if owns_database:
            database.close()


if __name__ == '__main__':
    print(process_qualification_batch())

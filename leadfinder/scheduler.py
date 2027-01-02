"""Small UTC scheduler for two daily searches and the five-minute AI worker."""
from __future__ import annotations

import logging
import os
import signal
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from .config import settings
from .db import LeadDB
from .run_search import run as run_search
from .worker import process_qualification_batch

logger = logging.getLogger(__name__)
SCHEDULER_INSTANCE_ID = str(uuid.uuid4())
SCHEDULER_STARTED_AT = datetime.now(timezone.utc).isoformat()


def _search_slots(now):
    """Return today's configured UTC search slots still within misfire grace."""
    current = now.astimezone(timezone.utc)
    grace = timedelta(minutes=settings.search_misfire_grace_minutes)
    slots = []
    for value in settings.search_schedule_utc:
        hour, minute = (int(part) for part in value.split(':', 1))
        scheduled = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if timedelta(0) <= current - scheduled <= grace:
            slots.append(scheduled.isoformat())
    return slots


def _qualification_slot(now):
    interval_seconds = settings.ai_batch_interval_minutes * 60
    timestamp = int(now.timestamp())
    slot_timestamp = timestamp - (timestamp % interval_seconds)
    return datetime.fromtimestamp(slot_timestamp, timezone.utc).isoformat()


def _process_operator_request(database, current):
    if not hasattr(database, 'claim_next_operator_request'):
        return None
    request = database.claim_next_operator_request(current)
    if request is None:
        return None
    try:
        if request['action'] == 'SEARCH':
            payload = request.get('payload') or {}
            result = run_search(
                query_ids=payload.get('query_ids'),
                countries=payload.get('countries'),
                trigger='manual',
            )
        elif request['action'] == 'PROCESS_BATCH':
            result = process_qualification_batch(now=current, force=True)
        else:
            raise ValueError(f"Unsupported operator action: {request['action']}")
        if isinstance(result, dict) and result.get('lock_busy'):
            reason = 'The requested operation is waiting for another active run to release its lock.'
            database.defer_operator_request(request['id'], reason, now=current)
            return f"{request['action']}_WAITING"
        database.finish_operator_request(request['id'], True, result=result, now=current)
        logger.info('Manual operator action %s completed: %s', request['id'], result)
        return request['action']
    except Exception as exc:
        database.finish_operator_request(request['id'], False, error=exc, now=current)
        logger.exception('Manual operator action %s failed', request['id'])
        return f"{request['action']}_FAILED"


def run_due_jobs(db=None, now=None):
    """Run due scheduled jobs and one queued operator action."""
    database = db or LeadDB(settings.database_path)
    current = now or datetime.now(timezone.utc)
    started = time.monotonic()
    outcomes = {
        'search_runs': 0, 'search_errors': 0, 'worker_runs': 0,
        'worker_errors': 0, 'operator_runs': 0, 'operator_errors': 0,
    }
    if hasattr(database, 'update_process_heartbeat'):
        database.update_process_heartbeat(
            'scheduler', SCHEDULER_INSTANCE_ID, SCHEDULER_STARTED_AT,
            {'discovery_schedule_utc': list(settings.search_schedule_utc),
             'qualification_interval_minutes': settings.ai_batch_interval_minutes}, current,
        )

    operator_action = _process_operator_request(database, current)
    if operator_action:
        if operator_action.endswith('_FAILED'):
            outcomes['operator_errors'] += 1
        elif not operator_action.endswith('_WAITING'):
            outcomes['operator_runs'] += 1

    # Do not run a second discovery or qualification operation in the same tick
    # as an operator-triggered run. The next scheduler poll resumes normal cadence.
    manual_search_ran = operator_action == 'SEARCH'
    manual_batch_ran = operator_action == 'PROCESS_BATCH'

    if not manual_search_ran:
        for slot in _search_slots(current):
            if not database.claim_scheduled_run('discovery', slot, current):
                continue
            try:
                result = run_search(trigger='scheduled')
                if isinstance(result, dict) and result.get('lock_busy'):
                    raise RuntimeError('Scheduled discovery could not acquire the discovery lock')
                database.finish_scheduled_run('discovery', slot, True, now=current)
                outcomes['search_runs'] += 1
                logger.info('Scheduled discovery completed for %s UTC: %s', slot, result)
            except Exception as exc:
                database.finish_scheduled_run('discovery', slot, False, error=exc, now=current)
                outcomes['search_errors'] += 1
                logger.exception('Scheduled discovery failed for %s UTC', slot)

    # Searches can take many minutes; leases and slots need the time as it is now.
    current += timedelta(seconds=int(time.monotonic() - started))
    worker_slot = _qualification_slot(current)
    if manual_batch_ran:
        # A manual batch satisfies this five-minute processing slot. Do not run a
        # second automatic batch moments later on the next scheduler poll.
        if database.claim_scheduled_run('qualification_batch', worker_slot, current):
            database.finish_scheduled_run('qualification_batch', worker_slot, True, now=current)
    elif database.claim_scheduled_run('qualification_batch', worker_slot, current):
        try:
            result = process_qualification_batch(now=current)
            database.finish_scheduled_run('qualification_batch', worker_slot, True, now=current)
            outcomes['worker_runs'] += 1
            logger.info('Scheduled qualification batch completed: %s', result)
        except Exception as exc:
            database.finish_scheduled_run('qualification_batch', worker_slot, False, error=exc, now=current)
            outcomes['worker_errors'] += 1
            logger.exception('Scheduled qualification batch failed')

    if hasattr(database, 'update_process_heartbeat'):
        database.update_process_heartbeat(
            'scheduler', SCHEDULER_INSTANCE_ID, SCHEDULER_STARTED_AT,
            {'last_outcome': outcomes}, datetime.now(timezone.utc),
        )
    return outcomes


def run_forever(stop_event=None, install_signal_handlers=True):
    """Run the scheduler loop until asked to stop.

    SIGTERM/SIGINT are handled gracefully so a platform shutdown can finish the
    current operation, close SQLite, and leave outstanding work recoverable.
    """
    logging.basicConfig(
        level=getattr(logging, os.getenv('LOG_LEVEL', 'INFO').upper(), logging.INFO),
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )
    stop_event = stop_event or threading.Event()
    previous_handlers = {}

    def request_stop(signum, _frame):
        logger.info('Scheduler received %s; stopping after the current operation.',
                    signal.Signals(signum).name)
        stop_event.set()

    if install_signal_handlers and threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGTERM, signal.SIGINT):
            previous_handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, request_stop)

    logger.info(
        'Scheduler started (UTC). Discovery: %s; AI batch: %d every %d minutes.',
        ', '.join(settings.search_schedule_utc),
        settings.ai_batch_size,
        settings.ai_batch_interval_minutes,
    )
    db = LeadDB(settings.database_path)
    try:
        while not stop_event.is_set():
            now = datetime.now(timezone.utc)
            # Bounded retention for execution markers, not lead or queue records.
            db.prune_scheduled_runs((now - timedelta(days=14)).isoformat())
            run_due_jobs(db=db, now=now)
            stop_event.wait(max(1, settings.scheduler_poll_seconds))
    except KeyboardInterrupt:
        logger.info('Scheduler interrupted; shutting down.')
    finally:
        db.close()
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
        logger.info('Scheduler stopped cleanly.')


if __name__ == '__main__':
    run_forever()

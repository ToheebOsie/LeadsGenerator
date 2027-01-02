import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from .qualify import QUALIFICATION_PROMPT_VERSION
from .redact import redact


SCHEMA = """CREATE TABLE IF NOT EXISTS leads(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 post_url TEXT NOT NULL UNIQUE,
 title TEXT,
 snippet TEXT,
 query_id TEXT,
 source_country TEXT,
 post_date TEXT,
 post_age_days INTEGER,
 public_access_verified INTEGER NOT NULL DEFAULT 0,
 date_verified INTEGER NOT NULL DEFAULT 0,
 service_match TEXT,
 intent TEXT,
 summary TEXT,
 evidence TEXT,
 lead_score INTEGER,
 score_breakdown TEXT,
 score_explanations TEXT,
 confidence REAL,
 evidence_quotes TEXT,
 qualification_classification TEXT,
 notification_eligible INTEGER NOT NULL DEFAULT 0,
 qualification_review_required INTEGER NOT NULL DEFAULT 0,
 qualification_block_reason TEXT,
 qualification_provider TEXT,
 qualification_model TEXT,
 qualification_prompt_version TEXT,
 qualification_completed_at TEXT,
 status TEXT NOT NULL,
 rejection_reason TEXT,
 first_seen_at TEXT NOT NULL,
 last_checked_at TEXT NOT NULL,
 notified_at TEXT,
 verification_http_status INTEGER,
 verification_requested_url TEXT,
 verification_final_url TEXT,
 verification_page_type TEXT,
 verification_evidence TEXT,
 verification_checked_at TEXT,
 date_eligibility_basis TEXT,
 search_date_filter_start TEXT,
 search_date_filter_end TEXT,
 date_confidence TEXT,
 search_query TEXT,
 search_executed_at TEXT,
 search_provider TEXT,
 search_result_date TEXT,
 outreach_context TEXT,
 outreach_pathways_json TEXT,
 has_actionable_pathway INTEGER NOT NULL DEFAULT 0,
 recommended_action TEXT
);
CREATE INDEX IF NOT EXISTS idx_leads_first_seen_desc
 ON leads(first_seen_at DESC,id DESC);
"""

QUEUE_SCHEMA = """
CREATE TABLE IF NOT EXISTS qualification_jobs(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 post_url TEXT NOT NULL UNIQUE,
 post_text TEXT NOT NULL,
 outreach_context TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'QUEUED',
 attempt_count INTEGER NOT NULL DEFAULT 0,
 next_attempt_at TEXT NOT NULL,
 locked_until TEXT,
 last_error TEXT,
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_qualification_jobs_ready
 ON qualification_jobs(status,next_attempt_at,created_at);
CREATE TABLE IF NOT EXISTS qualification_worker_lock(
 id INTEGER PRIMARY KEY CHECK(id=1),
 owner TEXT NOT NULL,
 locked_until TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scheduled_runs(
 job_name TEXT NOT NULL,
 scheduled_for TEXT NOT NULL,
 status TEXT NOT NULL,
 attempt_count INTEGER NOT NULL DEFAULT 0,
 started_at TEXT,
 completed_at TEXT,
 next_attempt_at TEXT,
 last_error TEXT,
 PRIMARY KEY(job_name,scheduled_for)
);
CREATE INDEX IF NOT EXISTS idx_scheduled_runs_due
 ON scheduled_runs(status,next_attempt_at);

CREATE TABLE IF NOT EXISTS discovery_lock(
 id INTEGER PRIMARY KEY CHECK(id=1),
 owner TEXT NOT NULL,
 locked_until TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS discovery_runs(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 trigger TEXT NOT NULL,
 status TEXT NOT NULL,
 query_ids_json TEXT NOT NULL,
 countries_json TEXT NOT NULL,
 started_at TEXT NOT NULL,
 completed_at TEXT,
 result_json TEXT,
 last_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_discovery_runs_started ON discovery_runs(started_at DESC);

CREATE TABLE IF NOT EXISTS operator_requests(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 action TEXT NOT NULL,
 payload_json TEXT NOT NULL DEFAULT '{}',
 status TEXT NOT NULL DEFAULT 'QUEUED',
 created_at TEXT NOT NULL,
 started_at TEXT,
 completed_at TEXT,
 updated_at TEXT NOT NULL,
 result_json TEXT,
 last_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_operator_requests_ready ON operator_requests(status,id);

CREATE TABLE IF NOT EXISTS activity_log(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 created_at TEXT NOT NULL,
 level TEXT NOT NULL,
 event TEXT NOT NULL,
 message TEXT NOT NULL,
 details_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_activity_log_created ON activity_log(created_at DESC);

CREATE TABLE IF NOT EXISTS process_heartbeats(
 process_name TEXT PRIMARY KEY,
 instance_id TEXT NOT NULL,
 started_at TEXT NOT NULL,
 last_seen_at TEXT NOT NULL,
 details_json TEXT
);

CREATE TABLE IF NOT EXISTS operational_settings(
 key TEXT PRIMARY KEY,
 value TEXT NOT NULL,
 updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telegram_deliveries(
 post_url TEXT NOT NULL,
 chat_id TEXT NOT NULL,
 delivered_at TEXT,
 attempts INTEGER NOT NULL DEFAULT 0,
 last_error TEXT,
 updated_at TEXT NOT NULL,
 PRIMARY KEY(post_url,chat_id)
);
CREATE INDEX IF NOT EXISTS idx_telegram_deliveries_post ON telegram_deliveries(post_url);
"""


MIGRATIONS = {
    "notified_at": "ALTER TABLE leads ADD COLUMN notified_at TEXT",
    "source_country": "ALTER TABLE leads ADD COLUMN source_country TEXT",
    "confidence": "ALTER TABLE leads ADD COLUMN confidence REAL",
    "score_breakdown": "ALTER TABLE leads ADD COLUMN score_breakdown TEXT",
    "score_explanations": "ALTER TABLE leads ADD COLUMN score_explanations TEXT",
    "qualification_completed_at": "ALTER TABLE leads ADD COLUMN qualification_completed_at TEXT",
    "verification_http_status": "ALTER TABLE leads ADD COLUMN verification_http_status INTEGER",
    "verification_requested_url": "ALTER TABLE leads ADD COLUMN verification_requested_url TEXT",
    "verification_final_url": "ALTER TABLE leads ADD COLUMN verification_final_url TEXT",
    "verification_page_type": "ALTER TABLE leads ADD COLUMN verification_page_type TEXT",
    "verification_evidence": "ALTER TABLE leads ADD COLUMN verification_evidence TEXT",
    "verification_checked_at": "ALTER TABLE leads ADD COLUMN verification_checked_at TEXT",
    "date_eligibility_basis": "ALTER TABLE leads ADD COLUMN date_eligibility_basis TEXT",
    "search_date_filter_start": "ALTER TABLE leads ADD COLUMN search_date_filter_start TEXT",
    "search_date_filter_end": "ALTER TABLE leads ADD COLUMN search_date_filter_end TEXT",
    "date_confidence": "ALTER TABLE leads ADD COLUMN date_confidence TEXT",
    "search_query": "ALTER TABLE leads ADD COLUMN search_query TEXT",
    "search_executed_at": "ALTER TABLE leads ADD COLUMN search_executed_at TEXT",
    "search_provider": "ALTER TABLE leads ADD COLUMN search_provider TEXT",
    "search_result_date": "ALTER TABLE leads ADD COLUMN search_result_date TEXT",
    "evidence_quotes": "ALTER TABLE leads ADD COLUMN evidence_quotes TEXT",
    "qualification_classification": "ALTER TABLE leads ADD COLUMN qualification_classification TEXT",
    "notification_eligible": "ALTER TABLE leads ADD COLUMN notification_eligible INTEGER NOT NULL DEFAULT 0",
    "qualification_review_required": "ALTER TABLE leads ADD COLUMN qualification_review_required INTEGER NOT NULL DEFAULT 0",
    "qualification_block_reason": "ALTER TABLE leads ADD COLUMN qualification_block_reason TEXT",
    "qualification_provider": "ALTER TABLE leads ADD COLUMN qualification_provider TEXT",
    "qualification_model": "ALTER TABLE leads ADD COLUMN qualification_model TEXT",
    "qualification_prompt_version": "ALTER TABLE leads ADD COLUMN qualification_prompt_version TEXT",
    "outreach_context": "ALTER TABLE leads ADD COLUMN outreach_context TEXT",
    "outreach_pathways_json": "ALTER TABLE leads ADD COLUMN outreach_pathways_json TEXT",
    "has_actionable_pathway": "ALTER TABLE leads ADD COLUMN has_actionable_pathway INTEGER NOT NULL DEFAULT 0",
    "recommended_action": "ALTER TABLE leads ADD COLUMN recommended_action TEXT",
}


def _as_utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class LeadDB:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.executescript(QUEUE_SCHEMA)
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(leads)")}
        for column, sql in MIGRATIONS.items():
            if column not in columns:
                self.conn.execute(sql)
        queue_columns = {row[1] for row in self.conn.execute("PRAGMA table_info(qualification_jobs)")}
        if 'outreach_context' not in queue_columns:
            self.conn.execute("ALTER TABLE qualification_jobs ADD COLUMN outreach_context TEXT NOT NULL DEFAULT ''")
        # Existing AI decisions predate verbatim evidence and the stronger
        # notification policy. Preserve their scores for inspection, but keep
        # them out of automatic Telegram delivery until a human reviews them.
        self.conn.execute(
            """UPDATE leads
               SET qualification_classification='manual_review',
                   qualification_review_required=1,
                   notification_eligible=0,
                   qualification_block_reason=COALESCE(
                       qualification_block_reason,
                       'Legacy qualification predates evidence-backed notification safeguards; review manually.'
                   )
               WHERE lead_score IS NOT NULL AND qualification_classification IS NULL"""
        )
        # A stored score (including numeric zero) means qualification completed.
        # Backfill the new explicit timestamp for records created before v0.3.10.
        self.conn.execute(
            """UPDATE leads SET qualification_completed_at=last_checked_at
               WHERE lead_score IS NOT NULL AND qualification_completed_at IS NULL"""
        )
        self.conn.execute(
            """UPDATE leads SET notification_eligible=0,qualification_review_required=1,
                   qualification_block_reason='Scored under an older policy; review before contacting.'
               WHERE notified_at IS NULL AND notification_eligible=1
                 AND qualification_prompt_version IS NOT NULL AND qualification_prompt_version<>?""",
            (QUALIFICATION_PROMPT_VERSION,),
        )
        for table, column in (('discovery_runs', 'last_error'), ('operator_requests', 'last_error'),
                              ('scheduled_runs', 'last_error'), ('qualification_jobs', 'last_error'),
                              ('telegram_deliveries', 'last_error'), ('activity_log', 'message')):
            rows = self.conn.execute(
                f"SELECT rowid AS rid,{column} AS v FROM {table} WHERE {column} LIKE '%key=%' OR {column} LIKE '%/bot%'"
            ).fetchall()
            for row in rows:
                if redact(row['v']) != row['v']:
                    self.conn.execute(f'UPDATE {table} SET {column}=? WHERE rowid=?', (redact(row['v']), row['rid']))
        self.conn.commit()

    def upsert(self, candidate, verification, qualification=None, now=None):
        now = now or datetime.now(timezone.utc)
        current = _as_utc(now)
        post_date = verification.post_date
        date_value = _as_utc(post_date).isoformat() if post_date else None
        age = int((current - _as_utc(post_date)).total_seconds() // 86400) if post_date else None
        qualification = qualification or {}
        transient = verification.status == 'PENDING' and (
            verification.page_type == 'fetch_error'
            or verification.http_status == 429
            or (verification.http_status or 0) >= 500
        )
        if transient:
            kept = self.conn.execute(
                "UPDATE leads SET last_checked_at=? WHERE post_url=? AND status='PASS'",
                (current.isoformat(), candidate.url),
            )
            if kept.rowcount:
                self.conn.commit()
                return
        values = (
            candidate.url,
            candidate.title,
            candidate.snippet,
            candidate.query_id,
            getattr(candidate, "source_country", ""),
            date_value,
            age,
            int(verification.public_access_verified),
            int(post_date is not None),
            qualification.get("service_match"),
            qualification.get("intent"),
            qualification.get("summary"),
            qualification.get("evidence"),
            qualification.get("score"),
            json.dumps(qualification.get("score_breakdown", {})) if qualification else None,
            qualification.get("confidence"),
            verification.status,
            verification.reason,
            current.isoformat(),
            current.isoformat(),
            verification.http_status,
            verification.requested_url or candidate.url,
            verification.final_url or candidate.url,
            verification.page_type,
            verification.verification_evidence,
            verification.verified_at or current.isoformat(),
            verification.date_eligibility_basis,
            getattr(candidate, "search_date_filter_start", None),
            getattr(candidate, "search_date_filter_end", None),
            verification.date_confidence,
            getattr(candidate, "search_query", None),
            getattr(candidate, "search_executed_at", None),
            getattr(candidate, "search_provider", None),
            getattr(candidate, "search_result_date", None),
            getattr(verification, "outreach_context", ""),
        )
        self.conn.execute(
            """INSERT INTO leads(
                post_url,title,snippet,query_id,source_country,post_date,post_age_days,
                public_access_verified,date_verified,service_match,intent,summary,
                evidence,lead_score,score_breakdown,confidence,status,rejection_reason,
                first_seen_at,last_checked_at,verification_http_status,
                verification_requested_url,verification_final_url,verification_page_type,
                verification_evidence,verification_checked_at,date_eligibility_basis,
                search_date_filter_start,search_date_filter_end,date_confidence,
                search_query,search_executed_at,search_provider,search_result_date,outreach_context
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(post_url) DO UPDATE SET
                title=excluded.title,
                snippet=excluded.snippet,
                query_id=excluded.query_id,
                source_country=COALESCE(NULLIF(excluded.source_country,''),leads.source_country),
                post_date=excluded.post_date,
                post_age_days=excluded.post_age_days,
                public_access_verified=excluded.public_access_verified,
                date_verified=excluded.date_verified,
                service_match=COALESCE(excluded.service_match,leads.service_match),
                intent=COALESCE(excluded.intent,leads.intent),
                summary=COALESCE(excluded.summary,leads.summary),
                evidence=COALESCE(excluded.evidence,leads.evidence),
                lead_score=COALESCE(excluded.lead_score,leads.lead_score),
                score_breakdown=COALESCE(excluded.score_breakdown,leads.score_breakdown),
                confidence=COALESCE(excluded.confidence,leads.confidence),
                status=excluded.status,
                rejection_reason=excluded.rejection_reason,
                last_checked_at=excluded.last_checked_at,
                verification_http_status=excluded.verification_http_status,
                verification_requested_url=excluded.verification_requested_url,
                verification_final_url=excluded.verification_final_url,
                verification_page_type=excluded.verification_page_type,
                verification_evidence=excluded.verification_evidence,
                verification_checked_at=excluded.verification_checked_at,
                date_eligibility_basis=excluded.date_eligibility_basis,
                search_date_filter_start=excluded.search_date_filter_start,
                search_date_filter_end=excluded.search_date_filter_end,
                date_confidence=excluded.date_confidence,
                search_query=excluded.search_query,
                search_executed_at=excluded.search_executed_at,
                search_provider=excluded.search_provider,
                search_result_date=excluded.search_result_date,
                outreach_context=COALESCE(NULLIF(excluded.outreach_context,''),leads.outreach_context)""",
            values,
        )
        if qualification.get("score") is not None:
            self.conn.execute(
                """UPDATE leads SET score_explanations=COALESCE(?,score_explanations),
                   qualification_completed_at=COALESCE(qualification_completed_at,?)
                   WHERE post_url=?""",
                (json.dumps(qualification.get("score_explanations", {})), current.isoformat(), candidate.url),
            )
        self.conn.commit()

    def should_notify(self, url):
        row = self.conn.execute(
            "SELECT notified_at FROM leads WHERE post_url=?", (url,)
        ).fetchone()
        return bool(row is not None and row["notified_at"] is None)

    def mark_notified(self, url, when=None):
        self.conn.execute(
            "UPDATE leads SET notified_at=? WHERE post_url=?",
            ((when or datetime.now(timezone.utc)).isoformat(), url),
        )
        self.conn.commit()

    def list_telegram_delivered_recipients(self, url):
        rows = self.conn.execute(
            "SELECT chat_id FROM telegram_deliveries WHERE post_url=? AND delivered_at IS NOT NULL",
            (url,),
        ).fetchall()
        return {row['chat_id'] for row in rows}

    def telegram_retry_due(self, url, chat_id, now=None):
        """Three quick attempts, then back off exponentially up to one day."""
        row = self.conn.execute(
            'SELECT attempts,updated_at FROM telegram_deliveries WHERE post_url=? AND chat_id=?',
            (url, str(chat_id)),
        ).fetchone()
        if row is None or row['attempts'] < 3:
            return True
        delay = min(86400, 300 * 2 ** min(row['attempts'] - 2, 9))
        current = _as_utc(now or datetime.now(timezone.utc))
        return current >= _as_utc(row['updated_at']) + timedelta(seconds=delay)

    def mark_telegram_delivery(self, url, chat_id, when=None):
        current = _as_utc(when or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            """INSERT INTO telegram_deliveries(post_url,chat_id,delivered_at,attempts,last_error,updated_at)
               VALUES(?,?,?,1,NULL,?)
               ON CONFLICT(post_url,chat_id) DO UPDATE SET delivered_at=excluded.delivered_at,
               attempts=telegram_deliveries.attempts+1,last_error=NULL,updated_at=excluded.updated_at""",
            (url, str(chat_id), current, current),
        )
        self.conn.commit()

    def record_telegram_delivery_failure(self, url, chat_id, error, when=None):
        current = _as_utc(when or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            """INSERT INTO telegram_deliveries(post_url,chat_id,delivered_at,attempts,last_error,updated_at)
               VALUES(?,?,NULL,1,?,?)
               ON CONFLICT(post_url,chat_id) DO UPDATE SET attempts=telegram_deliveries.attempts+1,
               last_error=excluded.last_error,updated_at=excluded.updated_at""",
            (url, str(chat_id), redact(error)[:1000], current),
        )
        self.conn.commit()

    def enqueue_qualification(self, url, post_text, now=None, outreach_context=''):
        """Queue a verified candidate once; the source text survives process restarts."""
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        if not post_text or not post_text.strip():
            return False
        lead = self.conn.execute(
            "SELECT status,public_access_verified,lead_score FROM leads WHERE post_url=?", (url,)
        ).fetchone()
        if lead is None or lead['status'] != 'PASS' or not lead['public_access_verified']:
            return False
        # Do not enqueue already-qualified leads. Existing failed jobs remain visible
        # for operator review instead of being silently reset on every rediscovery.
        if lead['lead_score'] is not None:
            return False
        cursor = self.conn.execute(
            """INSERT OR IGNORE INTO qualification_jobs(
                post_url,post_text,outreach_context,status,attempt_count,next_attempt_at,created_at,updated_at
            ) VALUES(?,?,?,'QUEUED',0,?,?,?)""",
            (url, post_text, str(outreach_context or '')[:4000], current, current, current),
        )
        self.conn.commit()
        return cursor.rowcount == 1

    def acquire_qualification_worker_lock(self, owner, now=None, lease_seconds=900):
        current = _as_utc(now or datetime.now(timezone.utc))
        until = current + timedelta(seconds=lease_seconds)
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            row = self.conn.execute(
                'SELECT owner,locked_until FROM qualification_worker_lock WHERE id=1'
            ).fetchone()
            if row is not None and row['locked_until'] > current.isoformat():
                self.conn.rollback()
                return False
            self.conn.execute(
                """INSERT INTO qualification_worker_lock(id,owner,locked_until) VALUES(1,?,?)
                   ON CONFLICT(id) DO UPDATE SET owner=excluded.owner,locked_until=excluded.locked_until""",
                (owner, until.isoformat()),
            )
            self.conn.commit()
            return True
        except Exception:
            self.conn.rollback()
            raise

    def release_qualification_worker_lock(self, owner):
        self.conn.execute('DELETE FROM qualification_worker_lock WHERE id=1 AND owner=?', (owner,))
        self.conn.commit()

    def claim_qualification_batch(self, limit=5, now=None, lock_seconds=900, max_attempts=5):
        """Atomically claim due jobs and recover jobs whose worker lease expired."""
        current = _as_utc(now or datetime.now(timezone.utc))
        current_text = current.isoformat()
        locked_until = (current + timedelta(seconds=lock_seconds)).isoformat()
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            self.conn.execute(
                """UPDATE qualification_jobs SET status='FAILED',locked_until=NULL,
                   last_error='Worker stopped repeatedly while processing this job.',updated_at=?
                   WHERE status='PROCESSING' AND locked_until<=? AND attempt_count>=?""",
                (current_text, current_text, max_attempts),
            )
            self.conn.execute(
                """UPDATE qualification_jobs SET status='QUEUED',locked_until=NULL,
                   updated_at=? WHERE status='PROCESSING' AND locked_until<=?""",
                (current_text, current_text),
            )
            rows = self.conn.execute(
                """SELECT id,post_url,post_text,outreach_context,attempt_count FROM qualification_jobs
                   WHERE status='QUEUED' AND next_attempt_at<=?
                   ORDER BY created_at,id LIMIT ?""",
                (current_text, max(1, int(limit))),
            ).fetchall()
            for row in rows:
                self.conn.execute(
                    """UPDATE qualification_jobs SET status='PROCESSING',attempt_count=attempt_count+1,
                       locked_until=?,updated_at=? WHERE id=? AND status='QUEUED'""",
                    (locked_until, current_text, row['id']),
                )
            claimed_ids = [row['id'] for row in rows]
            if not claimed_ids:
                self.conn.commit()
                return []
            placeholders = ','.join('?' for _ in claimed_ids)
            claimed = self.conn.execute(
                f"""SELECT id,post_url,post_text,outreach_context,attempt_count FROM qualification_jobs
                    WHERE id IN ({placeholders}) AND status='PROCESSING' ORDER BY created_at,id""",
                claimed_ids,
            ).fetchall()
            self.conn.commit()
            return [dict(row) for row in claimed]
        except Exception:
            self.conn.rollback()
            raise

    def complete_qualification_job(self, job_id, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        row = self.conn.execute('SELECT post_url FROM qualification_jobs WHERE id=?', (job_id,)).fetchone()
        self.conn.execute(
            """UPDATE qualification_jobs SET status='COMPLETED',post_text='',outreach_context='',locked_until=NULL,
               last_error=NULL,completed_at=?,updated_at=? WHERE id=? AND status='PROCESSING'""",
            (current, current, job_id),
        )
        if row is not None:
            self.conn.execute('UPDATE leads SET outreach_context=NULL WHERE post_url=?', (row['post_url'],))
        self.conn.commit()

    def fail_qualification_jobs(self, job_ids, error, max_attempts=5, retry_delay_seconds=300, now=None):
        current = _as_utc(now or datetime.now(timezone.utc))
        message = redact(error)[:1000]
        retry_at = (current + timedelta(seconds=max(1, retry_delay_seconds))).isoformat()
        for job_id in job_ids:
            row = self.conn.execute(
                'SELECT attempt_count FROM qualification_jobs WHERE id=? AND status=\'PROCESSING\'',
                (job_id,),
            ).fetchone()
            if row is None:
                continue
            final = row['attempt_count'] >= max_attempts
            self.conn.execute(
                """UPDATE qualification_jobs SET status=?,locked_until=NULL,last_error=?,
                   next_attempt_at=?,updated_at=? WHERE id=?""",
                ('FAILED' if final else 'QUEUED', message, retry_at, current.isoformat(), job_id),
            )
        self.conn.commit()

    def save_qualification(self, url, qualification):
        classification = qualification.get('qualification_classification', 'not_qualified')
        review_required = bool(qualification.get('qualification_review_required', False))
        has_actionable_pathway = bool(qualification.get('has_actionable_pathway', False))
        notification_eligible = bool(
            qualification.get('notification_eligible', False)
            and has_actionable_pathway
            and (
                (classification == 'qualified_lead' and not review_required)
                or classification == 'diagnostic_opportunity'
            )
        )
        completed_at = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """UPDATE leads SET service_match=?,intent=?,summary=?,evidence=?,lead_score=?,
               score_breakdown=?,score_explanations=?,confidence=?,evidence_quotes=?,qualification_classification=?,
               notification_eligible=?,qualification_review_required=?,qualification_block_reason=?,
               qualification_provider=?,qualification_model=?,qualification_prompt_version=?,
               qualification_completed_at=?,last_checked_at=?,outreach_pathways_json=?,
               has_actionable_pathway=?,recommended_action=? WHERE post_url=?""",
            (qualification.get('service_match'), qualification.get('intent'),
             qualification.get('summary'), qualification.get('evidence'),
             qualification.get('score'), json.dumps(qualification.get('score_breakdown', {})),
             json.dumps(qualification.get('score_explanations', {})),
             qualification.get('confidence'), json.dumps(qualification.get('evidence_quotes', {})),
             classification,
             int(notification_eligible),
             int(review_required),
             qualification.get('qualification_block_reason'),
             qualification.get('qualification_provider'), qualification.get('qualification_model'),
             qualification.get('qualification_prompt_version'),
             completed_at, completed_at, json.dumps(qualification.get('outreach_pathways', {})),
             int(has_actionable_pathway), qualification.get('recommended_action'), url),
        )
        self.conn.commit()

    def get_lead(self, url):
        row = self.conn.execute('SELECT * FROM leads WHERE post_url=?', (url,)).fetchone()
        return dict(row) if row else None

    def list_pending_notifications(self, min_score=60, limit=50):
        rows = self.conn.execute(
            """SELECT * FROM leads WHERE status='PASS' AND public_access_verified=1
               AND notification_eligible=1 AND has_actionable_pathway=1 AND notified_at IS NULL
               AND (
                    (qualification_classification='qualified_lead'
                     AND qualification_review_required=0 AND lead_score>=?)
                    OR qualification_classification='diagnostic_opportunity'
               )
               ORDER BY (SELECT COALESCE(MAX(t.attempts),0) FROM telegram_deliveries t
                         WHERE t.post_url=leads.post_url AND t.delivered_at IS NULL),
                        last_checked_at LIMIT ?""",
            (min_score, max(1, int(limit))),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item['outreach_pathways'] = json.loads(item.get('outreach_pathways_json') or '{}')
            except (TypeError, ValueError):
                item['outreach_pathways'] = {}
            result.append(item)
        return result

    def qualification_queue_status(self):
        counts = {row['status']: row['count'] for row in self.conn.execute(
            'SELECT status,COUNT(*) AS count FROM qualification_jobs GROUP BY status'
        )}
        return {
            'queued': counts.get('QUEUED', 0),
            'processing': counts.get('PROCESSING', 0),
            'completed': counts.get('COMPLETED', 0),
            'failed': counts.get('FAILED', 0),
            'total': sum(counts.values()),
            'next_attempt_at': (lambda row: row['next_attempt_at'] if row else None)(
                self.conn.execute(
                    "SELECT next_attempt_at FROM qualification_jobs WHERE status='QUEUED' ORDER BY next_attempt_at LIMIT 1"
                ).fetchone()
            ),
            'oldest_queued_at': (lambda row: row['created_at'] if row else None)(
                self.conn.execute("SELECT created_at FROM qualification_jobs WHERE status='QUEUED' ORDER BY created_at LIMIT 1").fetchone()
            ),
            'oldest_processing_at': (lambda row: row['updated_at'] if row else None)(
                self.conn.execute("SELECT updated_at FROM qualification_jobs WHERE status='PROCESSING' ORDER BY updated_at LIMIT 1").fetchone()
            ),
        }

    def claim_scheduled_run(self, job_name, scheduled_for, now=None, max_attempts=3):
        """Claim a scheduled slot, retrying failed runs when their backoff has elapsed."""
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            row = self.conn.execute(
                'SELECT status,attempt_count,next_attempt_at,started_at FROM scheduled_runs WHERE job_name=? AND scheduled_for=?',
                (job_name, scheduled_for),
            ).fetchone()
            if row is not None:
                if row['status'] == 'COMPLETED' or row['attempt_count'] >= max_attempts:
                    self.conn.rollback()
                    return False
                if row['status'] == 'RUNNING':
                    started = row['started_at'] or current
                    stale_before = (_as_utc(datetime.fromisoformat(current)) - timedelta(minutes=30)).isoformat()
                    if started > stale_before:
                        self.conn.rollback()
                        return False
                if row['next_attempt_at'] and row['next_attempt_at'] > current:
                    self.conn.rollback()
                    return False
                attempt = row['attempt_count'] + 1
                self.conn.execute(
                    """UPDATE scheduled_runs SET status='RUNNING',attempt_count=?,started_at=?,
                       last_error=NULL WHERE job_name=? AND scheduled_for=?""",
                    (attempt, current, job_name, scheduled_for),
                )
            else:
                self.conn.execute(
                    """INSERT INTO scheduled_runs(job_name,scheduled_for,status,attempt_count,started_at)
                       VALUES(?,?,'RUNNING',1,?)""",
                    (job_name, scheduled_for, current),
                )
            self.conn.commit()
            return True
        except Exception:
            self.conn.rollback()
            raise

    def finish_scheduled_run(self, job_name, scheduled_for, success, error=None, now=None):
        current = _as_utc(now or datetime.now(timezone.utc))
        retry_at = (current + timedelta(minutes=5)).isoformat()
        self.conn.execute(
            """UPDATE scheduled_runs SET status=?,completed_at=?,next_attempt_at=?,last_error=?
               WHERE job_name=? AND scheduled_for=?""",
            ('COMPLETED' if success else 'FAILED', current.isoformat(), None if success else retry_at,
             None if success else redact(error)[:1000], job_name, scheduled_for),
        )
        self.record_activity(
            'INFO' if success else 'ERROR',
            'schedule.completed' if success else 'schedule.failed',
            f'Scheduled {job_name} run completed' if success else f'Scheduled {job_name} run failed: {redact(error)[:250]}',
            {'job_name': job_name, 'scheduled_for': scheduled_for}, now=current,
        )
        self.conn.commit()

    def prune_scheduled_runs(self, before):
        self.conn.execute('DELETE FROM scheduled_runs WHERE scheduled_for<?', (before,))
        self.conn.commit()


    def renew_discovery_lock(self, owner, now=None, lease_seconds=600):
        until = _as_utc(now or datetime.now(timezone.utc)) + timedelta(seconds=lease_seconds)
        self.conn.execute('UPDATE discovery_lock SET locked_until=? WHERE id=1 AND owner=?',
                          (until.isoformat(), owner))
        self.conn.commit()

    def list_post_urls(self):
        return [row[0] for row in self.conn.execute('SELECT post_url FROM leads ORDER BY id DESC')]

    def acquire_discovery_lock(self, owner, now=None, lease_seconds=600):
        current = _as_utc(now or datetime.now(timezone.utc))
        until = (current + timedelta(seconds=lease_seconds)).isoformat()
        current_text = current.isoformat()
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            row = self.conn.execute(
                'SELECT owner,locked_until FROM discovery_lock WHERE id=1'
            ).fetchone()
            if row is not None and row['locked_until'] > current_text:
                self.conn.rollback()
                return False
            self.conn.execute(
                """INSERT INTO discovery_lock(id,owner,locked_until) VALUES(1,?,?)
                   ON CONFLICT(id) DO UPDATE SET owner=excluded.owner,locked_until=excluded.locked_until""",
                (owner, until),
            )
            self.conn.commit()
            return True
        except Exception:
            self.conn.rollback()
            raise

    def release_discovery_lock(self, owner):
        self.conn.execute('DELETE FROM discovery_lock WHERE id=1 AND owner=?', (owner,))
        self.conn.commit()

    def start_discovery_run(self, trigger, query_ids, countries, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        cursor = self.conn.execute(
            """INSERT INTO discovery_runs(trigger,status,query_ids_json,countries_json,started_at)
               VALUES(?,?,?,?,?)""",
            (trigger, 'RUNNING', json.dumps(query_ids), json.dumps(countries), current),
        )
        run_id = cursor.lastrowid
        self.record_activity('INFO', 'discovery.started', f'{trigger.title()} discovery started',
                             {'run_id': run_id, 'query_ids': query_ids, 'countries': countries}, now=current)
        self.conn.commit()
        return run_id

    def finish_discovery_run(self, run_id, success, result=None, error=None, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            """UPDATE discovery_runs SET status=?,completed_at=?,result_json=?,last_error=? WHERE id=?""",
            ('COMPLETED' if success else 'FAILED', current,
             json.dumps(result, ensure_ascii=False) if result is not None else None,
             redact(error)[:1500] if error is not None else None, run_id),
        )
        self.record_activity('INFO' if success else 'ERROR',
                             'discovery.completed' if success else 'discovery.failed',
                             'Discovery completed' if success else f'Discovery failed: {redact(error)[:300]}',
                             {'run_id': run_id, 'result': result} if success else {'run_id': run_id}, now=current)
        self.conn.commit()

    def list_discovery_runs(self, limit=20):
        rows = self.conn.execute(
            'SELECT * FROM discovery_runs ORDER BY id DESC LIMIT ?', (max(1, min(int(limit), 100)),)
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            for key in ('query_ids_json', 'countries_json', 'result_json'):
                raw = item.pop(key, None)
                item[key.removesuffix('_json')] = json.loads(raw) if raw else None
            result.append(item)
        return result

    def enqueue_operator_request(self, action, payload=None, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        if action not in {'SEARCH', 'PROCESS_BATCH'}:
            raise ValueError('Unsupported operator action')
        cursor = self.conn.execute(
            """INSERT INTO operator_requests(action,payload_json,status,created_at,updated_at)
               VALUES(?,?,'QUEUED',?,?)""",
            (action, json.dumps(payload or {}), current, current),
        )
        self.record_activity('INFO', 'operator.requested', f'{action} requested',
                             {'request_id': cursor.lastrowid, 'action': action}, now=current)
        self.conn.commit()
        return cursor.lastrowid

    def claim_next_operator_request(self, now=None, stale_minutes=30):
        current = _as_utc(now or datetime.now(timezone.utc))
        current_text = current.isoformat()
        stale_before = (current - timedelta(minutes=stale_minutes)).isoformat()
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            self.conn.execute(
                """UPDATE operator_requests SET status='QUEUED',started_at=NULL,
                   updated_at=? WHERE status='RUNNING' AND started_at<=?""",
                (current_text, stale_before),
            )
            row = self.conn.execute(
                "SELECT id,action,payload_json FROM operator_requests WHERE status='QUEUED' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                self.conn.commit()
                return None
            self.conn.execute(
                "UPDATE operator_requests SET status='RUNNING',started_at=?,updated_at=? WHERE id=? AND status='QUEUED'",
                (current_text, current_text, row['id']),
            )
            self.conn.commit()
            return {'id': row['id'], 'action': row['action'], 'payload': json.loads(row['payload_json'] or '{}')}
        except Exception:
            self.conn.rollback()
            raise

    def defer_operator_request(self, request_id, reason, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            """UPDATE operator_requests SET status='QUEUED',started_at=NULL,completed_at=NULL,
               updated_at=?,last_error=? WHERE id=? AND status='RUNNING'""",
            (current, redact(reason)[:1000], request_id),
        )
        self.record_activity('WARNING', 'operator.deferred',
                             f'Operator request {request_id} deferred: {redact(reason)[:200]}',
                             {'request_id': request_id}, now=current)
        self.conn.commit()

    def finish_operator_request(self, request_id, success, result=None, error=None, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            """UPDATE operator_requests SET status=?,completed_at=?,updated_at=?,result_json=?,last_error=?
               WHERE id=?""",
            ('COMPLETED' if success else 'FAILED', current, current,
             json.dumps(result, ensure_ascii=False) if result is not None else None,
             redact(error)[:1500] if error is not None else None, request_id),
        )
        self.record_activity('INFO' if success else 'ERROR',
                             'operator.completed' if success else 'operator.failed',
                             f'Operator request {request_id} completed' if success else f'Operator request {request_id} failed',
                             {'request_id': request_id, 'result': result} if success else {'request_id': request_id},
                             now=current)
        self.conn.commit()

    def get_operator_request(self, request_id):
        row = self.conn.execute('SELECT * FROM operator_requests WHERE id=?', (request_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        for key in ('payload_json', 'result_json'):
            raw = item.pop(key, None)
            item[key.removesuffix('_json')] = json.loads(raw) if raw else None
        return item

    def list_operator_requests(self, limit=20):
        return [self.get_operator_request(row['id']) for row in self.conn.execute(
            'SELECT id FROM operator_requests ORDER BY id DESC LIMIT ?', (max(1, min(int(limit), 100)),)
        )]

    def record_activity(self, level, event, message, details=None, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            'INSERT INTO activity_log(created_at,level,event,message,details_json) VALUES(?,?,?,?,?)',
            (current, str(level).upper(), event, message, json.dumps(details, ensure_ascii=False) if details is not None else None),
        )

    def list_activity(self, limit=50):
        rows = self.conn.execute(
            'SELECT * FROM activity_log ORDER BY id DESC LIMIT ?', (max(1, min(int(limit), 200)),)
        ).fetchall()
        return [{**dict(row), 'details': json.loads(row['details_json']) if row['details_json'] else None}
                for row in rows]

    def update_process_heartbeat(self, process_name, instance_id, started_at, details=None, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            """INSERT INTO process_heartbeats(process_name,instance_id,started_at,last_seen_at,details_json)
               VALUES(?,?,?,?,?) ON CONFLICT(process_name) DO UPDATE SET
               instance_id=excluded.instance_id,started_at=excluded.started_at,
               last_seen_at=excluded.last_seen_at,details_json=excluded.details_json""",
            (process_name, instance_id, started_at, current,
             json.dumps(details or {}, ensure_ascii=False)),
        )
        self.conn.commit()

    def get_process_heartbeat(self, process_name):
        row = self.conn.execute('SELECT * FROM process_heartbeats WHERE process_name=?', (process_name,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item['details'] = json.loads(item.pop('details_json') or '{}')
        return item

    def set_operational_setting(self, key, value, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            """INSERT INTO operational_settings(key,value,updated_at) VALUES(?,?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at""",
            (key, str(value), current),
        )
        self.conn.commit()

    def get_operational_setting(self, key, default=None):
        row = self.conn.execute('SELECT value FROM operational_settings WHERE key=?', (key,)).fetchone()
        return row['value'] if row else default

    def requeue_zero_score_qualifications(self, limit=500, now=None):
        """Re-evaluate completed zero-score reviews using the current scoring policy.

        Only publicly accessible, date-eligible PASS leads with saved original post
        text are eligible. The existing score is retained until the new job completes;
        review/notification flags are disabled while the job is queued or processing.
        """
        current = _as_utc(now or datetime.now(timezone.utc))
        current_text = current.isoformat()
        safe_limit = max(1, min(int(limit), 500))
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            rows = self.conn.execute(
                """SELECT l.post_url,l.evidence,l.first_seen_at,l.title,l.snippet,l.outreach_pathways_json
                   FROM leads l
                   WHERE l.status='PASS' AND l.public_access_verified=1
                     AND l.lead_score=0 AND l.qualification_completed_at IS NOT NULL
                     AND l.notified_at IS NULL
                     AND COALESCE(l.qualification_prompt_version,'')<>?
                     AND l.evidence IS NOT NULL AND LENGTH(TRIM(l.evidence))>0
                     AND NOT EXISTS (
                         SELECT 1 FROM qualification_jobs q
                         WHERE q.post_url=l.post_url AND q.status IN ('QUEUED','PROCESSING')
                     )
                   ORDER BY l.first_seen_at DESC,l.id DESC LIMIT ?""",
                (QUALIFICATION_PROMPT_VERSION, safe_limit),
            ).fetchall()
            queued = 0
            for row in rows:
                try:
                    paths = json.loads(row['outreach_pathways_json'] or '{}')
                    saved = [*paths.get('emails', []), *paths.get('google_docs', [])]
                except (TypeError, ValueError, AttributeError):
                    saved = []
                context = '\n'.join(
                    str(part) for part in (row['title'], row['snippet'], *saved) if part)[:4000]
                cursor = self.conn.execute(
                    """INSERT INTO qualification_jobs(
                           post_url,post_text,outreach_context,status,attempt_count,next_attempt_at,
                           created_at,updated_at,locked_until,last_error,completed_at
                       ) VALUES(?,?,?,'QUEUED',0,?,?,?,NULL,NULL,NULL)
                       ON CONFLICT(post_url) DO UPDATE SET
                           post_text=excluded.post_text,outreach_context=excluded.outreach_context,
                           status='QUEUED',attempt_count=0,
                           next_attempt_at=excluded.next_attempt_at,locked_until=NULL,
                           last_error=NULL,updated_at=excluded.updated_at,completed_at=NULL
                       WHERE qualification_jobs.status NOT IN ('QUEUED','PROCESSING')""",
                    (row['post_url'], row['evidence'], context, current_text, current_text, current_text),
                )
                if cursor.rowcount != 1:
                    continue
                self.conn.execute(
                    """UPDATE leads SET qualification_classification='manual_review',
                       notification_eligible=0,qualification_review_required=1,
                       qualification_block_reason='Requalification queued to recalculate a previous zero score.',
                       qualification_completed_at=NULL
                       WHERE post_url=?""",
                    (row['post_url'],),
                )
                queued += 1
            if queued:
                self.record_activity(
                    'WARNING','qualification.zero_scores_requeued',
                    'Completed zero-score reviews queued for re-evaluation',
                    {'queued':queued,'limit':safe_limit},now=current,
                )
            self.conn.commit()
            return queued
        except Exception:
            self.conn.rollback()
            raise

    def list_failed_jobs(self, limit=50):
        rows = self.conn.execute(
            """SELECT q.id,q.post_url,q.status,q.attempt_count,q.next_attempt_at,q.last_error,
                      q.created_at,q.updated_at,l.title,l.lead_score,l.query_id,l.source_country
               FROM qualification_jobs q LEFT JOIN leads l ON l.post_url=q.post_url
               WHERE q.status='FAILED' ORDER BY q.updated_at DESC LIMIT ?""",
            (max(1, min(int(limit), 200)),),
        ).fetchall()
        return [dict(row) for row in rows]

    def retry_failed_job(self, job_id, now=None):
        current = _as_utc(now or datetime.now(timezone.utc)).isoformat()
        row = self.conn.execute(
            """SELECT q.post_url,q.post_text,l.status,l.public_access_verified
               FROM qualification_jobs q JOIN leads l ON l.post_url=q.post_url WHERE q.id=? AND q.status='FAILED'""",
            (job_id,),
        ).fetchone()
        if row is None or row['status'] != 'PASS' or not row['public_access_verified'] or not row['post_text']:
            return False
        self.conn.execute(
            """UPDATE qualification_jobs SET status='QUEUED',attempt_count=0,next_attempt_at=?,
               locked_until=NULL,last_error=NULL,updated_at=?,completed_at=NULL WHERE id=?""",
            (current, current, job_id),
        )
        self.record_activity('WARNING', 'qualification.retry_requested', 'Failed qualification job manually requeued',
                             {'job_id': job_id, 'post_url': row['post_url']}, now=current)
        self.conn.commit()
        return True

    @staticmethod
    def _admin_lead_filters(status=None, min_score=None, search=None):
        clauses, params = [], []
        if status and status.upper() in {'PASS', 'PENDING', 'REJECT'}:
            clauses.append('status=?')
            params.append(status.upper())
        if min_score is not None:
            clauses.append('lead_score>=?')
            params.append(int(min_score))
        if search:
            pattern = f'%{search[:120]}%'
            clauses.append('(post_url LIKE ? OR title LIKE ? OR snippet LIKE ? OR summary LIKE ? OR service_match LIKE ?)')
            params.extend([pattern] * 5)
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        return where, params

    def count_admin_leads(self, status=None, min_score=None, search=None):
        where, params = self._admin_lead_filters(status, min_score, search)
        row = self.conn.execute(f'SELECT COUNT(*) AS total FROM leads{where}', params).fetchone()
        return int(row['total'])

    def list_admin_leads(self, limit=25, offset=0, status=None, min_score=None, search=None):
        where, params = self._admin_lead_filters(status, min_score, search)
        params.extend([max(1, min(int(limit), 25)), max(0, int(offset))])
        rows = self.conn.execute(
            f"""SELECT id,post_url,title,snippet,query_id,source_country,post_date,post_age_days,
                       status,service_match,intent,summary,evidence,lead_score,score_breakdown,
                       score_explanations,confidence,qualification_classification,notification_eligible,
                       qualification_review_required,qualification_block_reason,evidence_quotes,
                       qualification_provider,qualification_model,qualification_prompt_version,
                       qualification_completed_at,outreach_pathways_json,has_actionable_pathway,recommended_action,
                       CASE WHEN qualification_completed_at IS NOT NULL THEN 'completed' ELSE 'pending' END AS qualification_review_status,
                       (SELECT q.status FROM qualification_jobs q WHERE q.post_url=leads.post_url LIMIT 1) AS qualification_job_status,
                       source_country AS search_country,
                       date_confidence,date_eligibility_basis,notified_at,first_seen_at,
                       first_seen_at AS discovered_at,last_checked_at
                FROM leads{where} ORDER BY first_seen_at DESC,id DESC LIMIT ? OFFSET ?""", params
        ).fetchall()
        return [dict(row) for row in rows]

    def close(self):
        self.conn.close()

    def list_leads(self, limit=100):
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM leads ORDER BY first_seen_at DESC LIMIT ?", (limit,)
        )]

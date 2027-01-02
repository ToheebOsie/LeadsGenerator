"""Environment-backed application settings."""
from dataclasses import dataclass
import os

from dotenv import load_dotenv

load_dotenv()


def _countries():
    raw = os.getenv('SEARCH_COUNTRIES', '').strip()
    values = [item.strip().lower() for item in raw.split(',') if item.strip()] if raw else [
        os.getenv('SEARCH_COUNTRY', 'us').strip().lower()
    ]
    return tuple(dict.fromkeys(values))


def _telegram_chat_ids():
    """Read plural chat IDs, falling back to the legacy singular variable."""
    raw = os.getenv('TELEGRAM_CHAT_IDS', '').strip()
    if not raw:
        raw = os.getenv('TELEGRAM_CHAT_ID', '').strip()
    return tuple(dict.fromkeys(item.strip() for item in raw.split(',') if item.strip()))


def _search_schedule():
    raw = os.getenv('SEARCH_SCHEDULE_UTC', '12:00,21:00')
    values = tuple(item.strip() for item in raw.split(',') if item.strip())
    for value in values:
        try:
            hour, minute = (int(part) for part in value.split(':', 1))
        except (ValueError, TypeError) as exc:
            raise ValueError(f'Invalid SEARCH_SCHEDULE_UTC entry: {value!r}; expected HH:MM') from exc
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f'Invalid SEARCH_SCHEDULE_UTC entry: {value!r}; expected HH:MM')
    if not values:
        raise ValueError('SEARCH_SCHEDULE_UTC must contain at least one HH:MM time')
    return values


@dataclass(frozen=True)
class Settings:
    search_provider: str = os.getenv('SEARCH_PROVIDER', 'serper')
    serper_api_key: str = os.getenv('SERPER_API_KEY', '')
    search_country: str = os.getenv('SEARCH_COUNTRY', 'us')
    search_countries: tuple = _countries()
    search_language: str = os.getenv('SEARCH_LANGUAGE', 'en')
    google_cse_api_key: str = os.getenv('GOOGLE_CSE_API_KEY', '')
    google_cse_cx: str = os.getenv('GOOGLE_CSE_CX', '')
    ai_provider: str = os.getenv('AI_PROVIDER', 'groq')
    groq_api_key: str = os.getenv('GROQ_API_KEY', '')
    groq_model: str = os.getenv('GROQ_MODEL', 'openai/gpt-oss-20b')
    gemini_api_key: str = os.getenv('GEMINI_API_KEY', '')
    gemini_model: str = os.getenv('GEMINI_MODEL', 'gemini-3.5-flash-lite')
    telegram_bot_token: str = os.getenv('TELEGRAM_BOT_TOKEN', '')
    # TELEGRAM_CHAT_ID is retained for backwards compatibility. Both settings
    # accept comma-separated IDs; TELEGRAM_CHAT_IDS takes precedence.
    telegram_chat_id: str = os.getenv('TELEGRAM_CHAT_ID', '')
    telegram_chat_ids: tuple = _telegram_chat_ids()
    database_path: str = os.getenv('DATABASE_PATH', './data/leads.sqlite3')
    max_post_age_days: int = int(os.getenv('MAX_POST_AGE_DAYS', '30'))
    min_lead_score: int = int(os.getenv('MIN_LEAD_SCORE', '60'))
    ai_min_confidence: float = float(os.getenv('AI_MIN_CONFIDENCE', '0.65'))
    search_results_per_query: int = int(os.getenv('SEARCH_RESULTS_PER_QUERY', '10'))
    search_query_limit: int = int(os.getenv('SEARCH_QUERY_LIMIT', '13'))
    search_schedule_utc: tuple = _search_schedule()
    search_misfire_grace_minutes: int = int(os.getenv('SEARCH_MISFIRE_GRACE_MINUTES', '90'))
    scheduler_poll_seconds: int = int(os.getenv('SCHEDULER_POLL_SECONDS', '10'))
    ai_batch_size: int = int(os.getenv('AI_BATCH_SIZE', '5'))
    ai_batch_interval_minutes: int = int(os.getenv('AI_BATCH_INTERVAL_MINUTES', '5'))
    ai_max_attempts: int = int(os.getenv('AI_MAX_ATTEMPTS', '5'))
    ai_retry_base_seconds: int = int(os.getenv('AI_RETRY_BASE_SECONDS', '300'))
    ai_worker_lock_seconds: int = int(os.getenv('AI_WORKER_LOCK_SECONDS', '900'))
    dashboard_api_token: str = os.getenv('DASHBOARD_API_TOKEN', '')
    scheduler_heartbeat_stale_seconds: int = int(os.getenv('SCHEDULER_HEARTBEAT_STALE_SECONDS', '300'))

    def __post_init__(self):
        if self.max_post_age_days < 1:
            raise ValueError('MAX_POST_AGE_DAYS must be at least 1')
        if self.ai_batch_size < 1:
            raise ValueError('AI_BATCH_SIZE must be at least 1')
        if self.ai_batch_interval_minutes < 1:
            raise ValueError('AI_BATCH_INTERVAL_MINUTES must be at least 1')
        if self.ai_max_attempts < 1:
            raise ValueError('AI_MAX_ATTEMPTS must be at least 1')
        if not 0.0 <= self.ai_min_confidence <= 1.0:
            raise ValueError('AI_MIN_CONFIDENCE must be between 0 and 1')
        if self.ai_retry_base_seconds < 1 or self.ai_worker_lock_seconds < 1:
            raise ValueError('AI retry and worker lock durations must be positive')
        if self.search_misfire_grace_minutes < 0:
            raise ValueError('SEARCH_MISFIRE_GRACE_MINUTES cannot be negative')
        if self.scheduler_heartbeat_stale_seconds < 10:
            raise ValueError('SCHEDULER_HEARTBEAT_STALE_SECONDS must be at least 10')


settings = Settings()

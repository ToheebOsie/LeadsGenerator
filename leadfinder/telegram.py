"""Telegram notification delivery."""
import logging

import httpx

logger = logging.getLogger(__name__)


def normalize_chat_ids(chat_ids):
    """Return unique, trimmed Telegram chat IDs from a string or iterable.

    A comma-separated string is accepted for convenient environment-variable use.
    IDs remain strings because Telegram also accepts channel usernames.
    """
    if chat_ids is None:
        return ()
    if isinstance(chat_ids, str):
        values = chat_ids.split(',')
    else:
        values = []
        for value in chat_ids:
            values.extend(str(value).split(','))
    return tuple(dict.fromkeys(value.strip() for value in values if value.strip()))


class TelegramNotifier:
    def __init__(self, token, chat_ids):
        self.token = (token or '').strip()
        self.chat_ids = normalize_chat_ids(chat_ids)
        # Compatibility for integrations that inspected the old attribute.
        self.chat_id = self.chat_ids[0] if len(self.chat_ids) == 1 else None

    @staticmethod
    def _message(lead):
        age_days = lead.get('age_days')
        if age_days is None:
            age_text = 'Not independently verified'
        else:
            age_text = f'{age_days} days'

        if lead.get('date_eligibility_basis') == 'google_search_filter':
            date_text = (
                'Date eligibility: provisional (Google search filter; '
                f"{lead.get('search_date_filter_start')} through "
                f"{lead.get('search_date_filter_end')})"
            )
        else:
            date_text = f'Date eligibility confidence: {lead.get("date_confidence") or "unknown"}'

        return (
            f"New Second Pair Editorial lead\nScore: {lead.get('score')}\n"
            f"Service: {lead.get('service_match')}\n"
            f"Intent: {lead.get('intent')}\nPost: {lead.get('url')}\n"
            f"Original post age: {age_text}\n{date_text}\n"
            f"Evidence: {lead.get('summary')}"
        )

    def send_lead_to(self, chat_id, lead):
        """Send one lead to one recipient; raise on a failed delivery."""
        if not self.token or not str(chat_id).strip():
            return False
        response = httpx.post(
            f'https://api.telegram.org/bot{self.token}/sendMessage',
            json={
                'chat_id': str(chat_id).strip(),
                'text': self._message(lead),
                'disable_web_page_preview': True,
            },
            timeout=15,
        )
        response.raise_for_status()
        return True

    def send_lead(self, lead):
        """Attempt every configured recipient independently.

        Returns True only when every recipient succeeds. The worker uses
        send_lead_to() with its delivery ledger so partial successes are not
        resent when a different recipient fails.
        """
        if not self.token or not self.chat_ids:
            return False
        all_sent = True
        for chat_id in self.chat_ids:
            try:
                if not self.send_lead_to(chat_id, lead):
                    all_sent = False
            except Exception as exc:
                all_sent = False
                logger.warning(
                    'Telegram notification failed for configured recipient (%s)',
                    type(exc).__name__,
                )
        return all_sent

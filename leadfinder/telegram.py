"""Telegram notification delivery."""
import logging
import re
from html import escape
from urllib.parse import urlparse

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
        def safe(value, limit=1200):
            return escape(str(value or '')[:limit], quote=True)

        def link(url, label, allowed_hosts):
            value = str(url or '').strip()
            try:
                parsed = urlparse(value)
                host = (parsed.hostname or '').lower().rstrip('.')
                valid_host = any(host == domain or host.endswith('.' + domain) for domain in allowed_hosts)
                if parsed.scheme != 'https' or not valid_host:
                    return ''
            except ValueError:
                return ''
            return f'<a href="{safe(value, 2000)}">{safe(label, 160)}</a>'

        age_days = lead.get('age_days')
        age_text = 'Not independently verified' if age_days is None else f'{age_days} days'
        if lead.get('date_eligibility_basis') == 'google_search_filter':
            date_text = (
                'Date eligibility: provisional (Google search filter; '
                f"{safe(lead.get('search_date_filter_start'), 40)} through "
                f"{safe(lead.get('search_date_filter_end'), 40)})"
            )
        else:
            date_text = f'Date eligibility confidence: {safe(lead.get("date_confidence") or "unknown", 40)}'

        classification = lead.get('qualification_classification') or 'qualified_lead'
        tier = ('Diagnostic opportunity · human review before outreach'
                if classification == 'diagnostic_opportunity' else 'Qualified paid-intent lead')
        pathways = lead.get('outreach_pathways') or {}
        if isinstance(pathways, str):
            try:
                import json
                pathways = json.loads(pathways)
            except (TypeError, ValueError):
                pathways = {}
        if not isinstance(pathways, dict):
            pathways = {}

        contact_lines = []
        emails = pathways.get('emails') or []
        docs = pathways.get('google_docs') or []
        if isinstance(emails, list):
            for email in emails[:5]:
                value = str(email or '')
                if re.fullmatch(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', value):
                    contact_lines.append(f'Email: <a href="mailto:{safe(value, 254)}">{safe(value, 254)}</a>')
        if isinstance(docs, list):
            for doc in docs[:3]:
                doc_link = link(doc, doc, ('docs.google.com', 'forms.gle'))
                if doc_link:
                    contact_lines.append('Google Doc/Form: ' + doc_link)
        if pathways.get('dm_invited'):
            contact_lines.append('DM invitation: explicitly present in the post')
        if pathways.get('public_comment_platform') in {'facebook', 'goodreads'}:
            contact_lines.append('Public comment route: ' + safe(str(pathways['public_comment_platform']).capitalize(), 30))
        contact_text = '\n'.join(contact_lines) if contact_lines else 'No actionable outreach route recorded'
        action = safe(lead.get('recommended_action') or
                      'Review the original post and determine whether a respectful outreach route exists.')
        post_url = link(lead.get('url'), lead.get('url') or 'Open public post',
                        ('facebook.com', 'goodreads.com', 'reddit.com', 'threads.com', 'threads.net', 'substack.com', 'instagram.com')) or safe(lead.get('url') or 'Open public post')
        return (
            '<b>New Second Pair Editorial opportunity</b>\n'
            f'Type: {safe(tier, 120)}\nScore: {safe(lead.get("score"), 20)}\n'
            f'Service: {safe(lead.get("service_match"), 100)}\n'
            f'Intent: {safe(lead.get("intent"), 40)}\nPost: {post_url}\n'
            f'Original post age: {safe(age_text, 80)}\n{date_text}\n'
            f'<b>Outreach pathways:</b>\n{contact_text}\n'
            f'<b>Recommended action:</b> {action}\n'
            f'<b>Evidence:</b> {safe(lead.get("summary"), 800)}'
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
                'parse_mode': 'HTML',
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

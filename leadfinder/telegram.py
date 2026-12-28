import httpx


class TelegramNotifier:
    def __init__(self, token, chat_id):
        self.token = token
        self.chat_id = chat_id

    def send_lead(self, lead):
        if not self.token or not self.chat_id:
            return False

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

        message = (
            f"New Second Pair Editorial lead\nScore: {lead.get('score')}\n"
            f"Service: {lead.get('service_match')}\n"
            f"Intent: {lead.get('intent')}\nPost: {lead.get('url')}\n"
            f"Original post age: {age_text}\n{date_text}\n"
            f"Evidence: {lead.get('summary')}"
        )
        response = httpx.post(
            f'https://api.telegram.org/bot{self.token}/sendMessage',
            json={
                'chat_id': self.chat_id,
                'text': message,
                'disable_web_page_preview': True,
            },
            timeout=15,
        )
        response.raise_for_status()
        return True

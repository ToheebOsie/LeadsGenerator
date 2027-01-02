from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Optional


@dataclass
class SearchCandidate:
    url: str
    title: str = ''
    snippet: str = ''
    query_id: str = ''
    source_country: str = ''
    # These fields are populated by the runner only after the search call returns
    # successfully. Search-result dates remain separate from Facebook post dates.
    search_query: str = ''
    search_provider: str = ''
    search_executed_at: Optional[str] = None
    search_date_filter_start: Optional[str] = None
    search_date_filter_end: Optional[str] = None
    search_result_date: Optional[str] = None


@dataclass
class Verification:
    status: str
    public_access_verified: bool
    authentication_required: Optional[bool]
    membership_required: Optional[bool]
    post_date: Optional[datetime]
    reason: str
    post_text: str = ''
    http_status: Optional[int] = None
    requested_url: str = ''
    final_url: str = ''
    page_type: str = 'unknown'
    verification_evidence: str = ''
    verified_at: str = ''
    date_eligibility_basis: Optional[str] = None
    date_confidence: Optional[str] = None
    # Public profile text is kept separate from the post so it can only be used
    # for deterministic contact-path extraction, never AI qualification evidence.
    outreach_context: str = ''


@dataclass
class Qualification:
    service_match: str
    intent: str
    summary: str
    score: int
    evidence: str

    def to_dict(self):
        return asdict(self)

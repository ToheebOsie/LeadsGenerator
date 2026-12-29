# Changelog

## v0.3.8 — Newest-first paginated lead table
- Sorted recent leads by first discovery timestamp (`first_seen_at`) descending, with lead ID as a stable tie-breaker; rechecks do not change the original discovery time.
- Added an explicit discovery timestamp to every lead row, rendered in the dashboard viewer's local timezone.
- Replaced the growing Load more list with Previous/Next pagination at exactly 25 leads per page.
- Added filtered result counts and page metadata to the admin leads API; search and status filters reset pagination to page one.
- Added tests for newest-first ordering, discovery timestamp exposure, page boundaries and filtered totals.

## v0.3.7 — Multi-recipient Telegram notifications
- Added `TELEGRAM_CHAT_IDS` for comma-separated Telegram recipients, with trimming and duplicate removal.
- Preserved `TELEGRAM_CHAT_ID` compatibility; it is used when the plural variable is unset and can also contain comma-separated IDs.
- Sends each lead to recipients independently so one failed delivery does not block the others.
- Added a persistent per-recipient delivery ledger so successful recipients are not sent duplicate notifications when another recipient fails; failed recipients are retried on later worker cycles.
- Updated environment examples and Railway deployment documentation.

## v0.3.6 — Author pain-point search expansion
- Added 10 focused author pain-point searches (A01–A10) as a separate dashboard category without replacing the existing Q01–Q10 buying-intent searches.
- Exposed the complete query catalogue in the dashboard while preserving the current scheduled default (first `SEARCH_QUERY_LIMIT` queries).
- Enabled manual runs to select any configured query, including expansion queries, while enforcing the configured per-run limit.
- Added grouped query presentation, descriptive query labels and visible query-attribution labels on leads.
- Documented how to include the expanded catalogue in scheduled discovery by deliberately increasing `SEARCH_QUERY_LIMIT`.
- Added tests for expanded query access, manual selection, query-limit enforcement and query attribution.

## v0.3.5 — Operator dashboard, manual controls and Railway deployment
- Added Railway deployment support: Dockerfile, dual-process supervisor, dynamic PORT binding, volume-backed SQLite path enforcement, graceful scheduler shutdown, and deployment instructions.

- Added a responsive browser dashboard at `/` with scheduler heartbeat, discovery schedule/history, queue metrics, lead review, failed jobs, operator requests and activity history.
- Added token-protected administrative API routes using `DASHBOARD_API_TOKEN` and `X-Admin-Token`.
- Added persistent manual search requests with selectable active query IDs and configured countries; the existing scheduler executes requests.
- Added persistent manual one-batch qualification requests, automatic qualification pause/resume, and eligible failed-job retry.
- Added SQLite discovery locking/history, operator request storage, activity logging, process heartbeat and operational settings migrations.
- Added tests for dashboard authentication, query/country validation, manual operation dispatch, retry, pause/resume, recovery and v0.3.4 database compatibility.

## v0.3.4 — Scheduled batch qualification

- Added durable qualification queue, batch qualification, Gemini/Groq providers, retries and UTC scheduling.

## v0.3.3 — Google-assisted date eligibility

- Added Google search date-filter provenance as a provisional alternative when the original Facebook publication date is unavailable.

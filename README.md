# Second Pair Editorial Lead Finder — v0.4.0

A conservative, public-post-only lead discovery application. It discovers potentially relevant author posts on Facebook, Goodreads, Reddit, Threads, Substack and Instagram through Google-assisted search, verifies public accessibility where platform pages expose enough evidence, applies date eligibility, and queues eligible posts for controlled AI qualification. The application does not log in, bypass access controls or send unsolicited private messages.

## v0.4.0 operating model

- **Discovery schedule:** runs the first `SEARCH_QUERY_LIMIT` precision search templates across the configured countries at **12:00 UTC** and **21:00 UTC** every day. The v0.4.0 default is 13 queries, covering all five clusters; the dashboard exposes the full catalogue for manual selection.
- **Persistent qualification queue:** every candidate must pass public-access verification and date eligibility before it can be queued. Post text and job state are stored in SQLite.
- **AI batches:** the worker sends up to **five candidates in one AI API request**. A batch starts every **five minutes** while the scheduler is running and queued work is available.
- **Provider selection:** `AI_PROVIDER=gemini`, `groq`, or `rules`. Gemini and Groq use the same prompt, result schema, source-evidence resolver and deterministic 100-point scoring rubric. The provider-suggested numeric score is ignored.
- **Recovery:** queued work survives process restarts. Expired processing leases are recovered. Failed requests retry with exponential backoff, honouring `Retry-After` when supplied. Each candidate result is matched by its queue job ID, so one missing result does not misassign another lead's score.
- **Single-flight worker:** a SQLite lease prevents concurrent worker instances from processing overlapping batches. Scheduler execution markers prevent duplicate scheduled slots.
- **Notification recovery:** qualification is saved before Telegram delivery. A failed Telegram notification does not rerun AI qualification; it remains pending and is retried during a later worker cycle.
- **Operator dashboard:** a responsive browser dashboard at `/` monitors the scheduler, discovery runs, queue, leads, failed jobs and activity. It distinguishes paid-intent leads from diagnostic opportunities and displays extracted outreach routes and a suggested next action. Manual searches and manual AI batches are persisted as operator requests and executed by the scheduler process.
- **Manual recovery:** dashboard operators can retry eligible failed jobs and pause/resume automatic qualification. Manual one-batch requests remain available while automatic qualification is paused.
- **Administrative protection:** configure `DASHBOARD_API_TOKEN`; dashboard data and write endpoints require it through the `X-Admin-Token` header. The UI holds the token in session storage for the current browser tab. `/health` remains a minimal unauthenticated health endpoint.

## Eligibility and safety rules

- Original publication timestamps exposed by the source platform take precedence. A verified old timestamp is rejected even when a Google date filter exists.
- If the original timestamp is unavailable, a candidate may pass date eligibility provisionally only when successful search execution records valid rolling `after:` / `before:` operators.
- Google result dates are stored separately and are never represented as original source-post dates.
- Missing or malformed search-date provenance remains `PENDING`.
- Public accessibility is independent and mandatory. Explicit private-group or membership restrictions are rejected; generic login pages, ambiguous unavailable content and temporary errors remain `PENDING`.
- A successful HTTP response alone does not establish public accessibility. Facebook keeps its existing strict individual-permalink and metadata checks. Goodreads verification accepts individual `/topic/show/` threads and isolates the original topic body; Reddit uses its public JSON representation for individual subreddit posts; Threads, Substack and Instagram require identifiable OG description/article content. Login interstitials, missing dates and ambiguous pages remain `PENDING` rather than being called public.
- Only HTTPS URLs on the configured public-platform hosts are considered. No cookies, social-platform credentials, browser profiles, login flows, group joins, private APIs, or access-control bypasses are used. Facebook's prior strict permalink checks remain unchanged.
- Only candidates with `status=PASS` and verified public accessibility are enqueued. This preserves the public-access and date gates before AI analysis.
- The score uses the rubric: buying intent 30, service fit 25, problem specificity 15, willingness to pay 15, readiness/urgency 10, evidenced target-market fit 5. The application ignores model-supplied component numbers and assigns points only after evidence validation. Evidence quotes are resolved to verbatim text from the original post. If a model quote is empty or cannot be matched, deterministic source-pattern fallbacks can locate a bounded exact excerpt from the original post; the model cannot invent evidence. Author residence still requires an explicit source match. Free/unpaid exchanges are excluded from automatic notifications and remain capped at 35. The model cannot infer location from search country.
- **Qualified paid leads** retain the existing safeguards: an explicit commercial request for a supported editorial service, exact source evidence for buying and service-fit claims, score at or above `MIN_LEAD_SCORE`, confidence at or above `AI_MIN_CONFIDENCE` (0.65 by default), public-access verification, date eligibility and at least one actionable outreach pathway. A score alone is never sufficient.
- **Diagnostic opportunities** are a separate notification tier for unblocked, evidence-backed manuscript needs in Manuscript Diagnostic, Developmental Editing, Revision Review, Alpha Reading or Beta Reading. They require confidence of at least 0.72, a score of at least 40 (or an extracted Google Docs/Form link), and an actionable pathway. They are explicitly labelled for human review before outreach; a live-document link may also qualify the route when the score is below 40. A diagnostic opportunity is not represented as a paid buyer.
- Qualifications are classified as **qualified lead**, **diagnostic opportunity**, **potential client**, or **not qualified**. Diagnostic opportunities require human review; potential clients are not automatically notified. Negated requests, explicit free exchanges, and editor self-promotion are excluded. The deterministic `rules` provider applies the same evidence and block rules, but is not calibrated to identify diagnostic opportunities at the AI confidence threshold.
- Existing qualifications from before v0.3.9 are moved to **manual review** because they do not contain the new evidence quotes; their stored scores and records are preserved, but they are not automatically notified. v0.3.10 records a separate qualification-completion timestamp, so a completed review with a score of zero is visibly distinct from a lead that has not yet been reviewed. The dashboard exposes each score component and the reason points were awarded or withheld. In v0.3.11 and later, operators can explicitly queue up to 500 completed zero-score, publicly verified leads with saved source text for re-evaluation under the current policy. Historical scores remain until each new job completes. Requalified records that pass the current notification safeguards may trigger Telegram alerts, so use this action deliberately.
- Comment counts are not collected or used for eligibility. Historical columns may remain for compatibility.

## Stack

- Python 3.11+
- FastAPI operator dashboard and token-protected administration API
- Serper.dev Google Search API adapter (or optional Google CSE adapter)
- Gemini GenerateContent API or Groq Chat Completions API for structured qualification; deterministic rules mode is available for development
- SQLite with additive migrations, persistent qualification jobs and scheduling locks
- Optional Telegram Bot API notifications

## Setup

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
```

Configure `.env` with search credentials and one AI provider. Generate a private dashboard token, for example:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Paste the generated value into `DASHBOARD_API_TOKEN`. Do not reuse a provider API key. Keep the dashboard bound to `127.0.0.1` for local use; do not expose it directly to the public internet without HTTPS, network access controls and a secured reverse proxy.

### Gemini (recommended when switching away from Groq)

```env
AI_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.5-flash-lite
```

### Groq

```env
AI_PROVIDER=groq
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-20b
```

The Gemini adapter uses the GenerateContent API's JSON response schema. The Groq adapter uses chat completions with a strict JSON schema on supported models. Both adapters return the same candidate-ID-keyed result format. Model availability and quotas are controlled by each provider; this application does not guarantee provider capacity.

### Search and schedule settings

```env
SEARCH_PROVIDER=serper
SERPER_API_KEY=your_serper_key
SEARCH_COUNTRIES=us,gb,ca,au
# Maximum number of search templates per run. Scheduled runs use the first N.
SEARCH_QUERY_LIMIT=13
SEARCH_RESULTS_PER_QUERY=10
MAX_POST_AGE_DAYS=30
MIN_LEAD_SCORE=60
AI_MIN_CONFIDENCE=0.65

SEARCH_SCHEDULE_UTC=12:00,21:00
AI_BATCH_SIZE=5
AI_BATCH_INTERVAL_MINUTES=5
AI_MAX_ATTEMPTS=5
AI_RETRY_BASE_SECONDS=300
AI_WORKER_LOCK_SECONDS=900
```

All schedule times are UTC. Lagos is UTC+1, so the default discovery runs occur at 13:00 and 22:00 Lagos time. The qualification worker runs on five-minute UTC boundaries. If the service is down, discovery runs missed by less than `SEARCH_MISFIRE_GRACE_MINUTES` are attempted after restart. Only run one scheduler process for a given SQLite database; database-level claims and worker leases provide additional protection against accidental duplicate instances.

Keep `.env` private. Serper performs discovery only. Each query includes rolling UTC `after:YYYY-MM-DD` and exclusive `before:YYYY-MM-DD` operators. Search provenance is recorded only after the provider request succeeds. Serper uses its existing `gl` country setting; Google CSE uses `gl` for country-relevant results. Serper's `tbs` parameter is not used.

## Search catalogue and precision clusters

The v0.4.0 catalogue contains 13 query templates grouped into five clusters:

- **D01–D04 — `direct_paid_hire`:** direct requests to hire editors, developmental/structural editors, line/copy editors, proofreaders and paid alpha/beta readers. The direct-hiring queries exclude common editor self-promotion and free-swap phrases.
- **G01–G02 — `open_google_docs`:** public posts that share Google Docs or Google Forms links for alpha/beta feedback, critique or ARC intake.
- **C01–C02 — `direct_email_and_dm_invites`:** public editorial calls that include an email route or explicitly invite a DM/message.
- **W01–W03 — `diagnostic_and_revision_wedge`:** manuscript assessment, conflicting feedback, revision paralysis and query/full-request rejection pain points.
- **GR01–GR02 — `goodreads_dedicated_groups`:** Goodreads topic searches focused on editor, assessment, alpha and beta-reading requests.

The default `SEARCH_QUERY_LIMIT=13` schedules all 13 templates. With four configured countries and two daily search slots, this represents up to 104 query-country searches per day before provider retries or manual runs. Reduce the limit if search-provider usage or cost is too high. Manual runs are also subject to the configured maximum. Each lead still stores its first/most-recent query attribution in `query_id`; the current database does not preserve a complete many-to-many list of all query matches.

The search adapter accepts HTTPS results only from `facebook.com`, `goodreads.com`, `reddit.com`, `threads.com`, `threads.net`, `substack.com` and `instagram.com`, including their subdomains. Login, signup, search, tag and hashtag utility paths are discarded before verification. Search-provider country is a relevance hint, not proof of the author's residence.

## Run the application

### Start the scheduler (required for automatic operation)

Run this as a long-lived process, separate from the API server:

```bash
python -m leadfinder.scheduler
```

The scheduler:

1. Runs discovery at 12:00 UTC and 21:00 UTC.
2. Checks the persistent qualification queue on the configured interval (five minutes by default).
3. Sends at most one batch request per worker tick, containing up to five candidates.
4. Retries provider failures and recovers expired worker leases.

Keep the scheduler process alive using your deployment platform's process manager. Do not start a copy of the scheduler for every web worker.

### Run a one-off discovery cycle

```bash
python -m leadfinder.run_search
```

This performs discovery, verification, eligibility and queue insertion. It does **not** call the AI provider inline.

### Process one qualification batch manually

```bash
python -m leadfinder.worker
```

This processes at most one due batch of up to five queued candidates. The persistent worker lock still applies.

### Start the dashboard and API

```bash
uvicorn leadfinder.app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` in your browser and enter the configured `DASHBOARD_API_TOKEN`. The token protects lead data and administrative operations; it is not the Serper, Gemini or Groq API key. Pausing automatic qualification takes effect on the next worker cycle and does not cancel a batch already in progress. Explicitly requested manual batches can still run while automatic processing is paused.

## Deploy to Railway

The repository includes a `Dockerfile` and `start_railway.py` for a single Railway persistent service. The launcher starts **one scheduler process and one FastAPI process**, supervises both, and stops them cleanly when Railway shuts the container down. If either child exits unexpectedly, the launcher exits non-zero so Railway can restart the service. It uses Railway's injected `PORT` and binds the web server to `0.0.0.0`.

### Railway setup

1. Push the **contents** of this project directory to a GitHub repository. The repository root (or Railway service Root Directory) must contain `Dockerfile`, `requirements.txt`, `start_railway.py`, `leadfinder/` and `config/`.
2. Create a Railway project and deploy a service from that GitHub repository. Railway detects the root `Dockerfile`; its `CMD` starts both application processes.
3. Attach one Railway Volume to this same service and set its mount path to `/app/data`. Do this before the first production run. The container uses `/app/data/leads.sqlite3` by default.
4. Keep the service at **one replica**. Railway volumes do not support replicas, and SQLite is designed here for one host with one scheduler.
5. Add the environment variables listed below in the Railway service's Variables panel. Do not upload `.env` or put credentials in Git.
6. Set the service healthcheck path to `/health` (the web process readiness check). Set the restart policy to `Always` or `On Failure`.
7. Generate a public Railway domain and open it over HTTPS. The dashboard still requires the `DASHBOARD_API_TOKEN` for protected API calls.
8. In the Volume settings, configure a daily backup schedule and verify that a backup has completed.

Required Railway variables:

```env
DATABASE_PATH=/app/data/leads.sqlite3
RAILWAY_VOLUME_MOUNT_PATH=/app/data
DASHBOARD_API_TOKEN=<random-secret-at-least-32-characters>
SEARCH_PROVIDER=serper
SERPER_API_KEY=<your-serper-key>
SEARCH_COUNTRIES=us,gb,ca,au
AI_PROVIDER=gemini
GEMINI_API_KEY=<your-gemini-key>
GEMINI_MODEL=<a-current-model-enabled-for-your-gemini-project>
SEARCH_SCHEDULE_UTC=12:00,21:00
AI_BATCH_SIZE=5
AI_BATCH_INTERVAL_MINUTES=5
```

For Telegram notifications, set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_IDS` to a comma-separated list of recipient chat IDs (for example, `123456789,987654321`). The legacy `TELEGRAM_CHAT_ID` variable remains supported and also accepts comma-separated IDs when `TELEGRAM_CHAT_IDS` is unset. If using Groq instead, set `AI_PROVIDER=groq`, `GROQ_API_KEY` and `GROQ_MODEL`; do not put both providers' secrets in source control. Railway injects `PORT` automatically; do not hardcode it.

Generate the dashboard token locally with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

The Railway launcher refuses to start if the dashboard token is missing/short or if `DATABASE_PATH` resolves outside `RAILWAY_VOLUME_MOUNT_PATH`. This path check prevents an accidental ephemeral database path; it cannot prove that the Railway Volume was actually attached, so confirm the mount in the Railway service settings. Never run a second scheduler or a second replica against this SQLite database.

### Deployment verification

After deployment:

- Visit `/health` and confirm the response reports version `0.4.0` and qualification policy version `8`.
- Open `/` and enter the dashboard token.
- Confirm the scheduler status changes to **online** after its first heartbeat (normally within one scheduler polling interval).
- Confirm the SQLite path points to `/app/data/leads.sqlite3` and the volume is mounted at `/app/data`.
- Queue one manual search for a single query and one country, then verify the request completes in the dashboard.
- Confirm a qualified candidate enters the queue and that one manual batch completes. Verify provider quotas and Telegram delivery separately; deployment smoke tests do not make external API calls.
- Restart/redeploy the service and confirm old leads, queued jobs and activity remain present.

The `/health` endpoint checks that the web application is serving. Use the dashboard's scheduler heartbeat separately to confirm the background process is alive; a healthy web process alone does not prove that scheduled discovery is running. Railway performs volume-backed redeployments with a brief service interruption, so schedule operationally sensitive manual actions accordingly.

Railway reference: [Dockerfile deployment](https://docs.railway.com/builds/dockerfiles), [healthchecks](https://docs.railway.com/deployments/healthchecks), [persistent volumes](https://docs.railway.com/volumes), and [volume backups](https://docs.railway.com/volumes/backups).

Important API routes (all `/admin/*` routes require `X-Admin-Token`):
- `GET /health` — minimal service health and version
- `GET /admin/overview` — scheduler heartbeat, next search, queue and lead counts
- `GET /admin/queries` — configured searchable queries and markets
- `POST /admin/search` — queue a search for selected query IDs and countries
- `POST /admin/queue/process` — queue one manual qualification batch
- `POST /admin/qualification/pause` and `/resume` — pause/resume automatic qualification
- `GET /admin/jobs?status=FAILED` and `POST /admin/jobs/{id}/retry` — inspect and retry failed jobs
- `GET /admin/leads`, `GET /admin/activity`, `GET /admin/runs` — monitoring data. The leads endpoint returns newest-first records, discovery timestamps, and filtered totals; the dashboard requests 25 leads per page.
- `GET /docs` — API documentation

## Database and recovery behaviour

The v0.3.5 upgrade adds the operator request queue, discovery locking/history, activity log, scheduler heartbeat and operational settings tables alongside the existing `qualification_jobs`, `qualification_worker_lock` and `scheduled_runs` tables. Existing `leads` records, IDs, decisions and relationships are not rewritten. Initialization is idempotent. The queue stores public post text until analysis is complete, so qualification does not depend on rediscovering or re-verifying the candidate after a restart. The full queued text is cleared when the job completes; a compact evidence excerpt remains with the lead result.

Jobs move through `QUEUED`, `PROCESSING`, `COMPLETED` or `FAILED`. A worker atomically claims due jobs, increments the attempt count and sets a lease. If the process dies while handling a batch, the lease expires and the jobs return to the queue. After `AI_MAX_ATTEMPTS`, a job is marked `FAILED` and remains available for inspection; it is not silently discarded. A successful qualification result is persisted before its job is marked completed.

Telegram notification failures do not reset a completed qualification. Only publicly accessible, date-eligible leads with `notification_eligible=1`, `has_actionable_pathway=1` and no prior delivery are eligible for Telegram delivery. Qualified paid leads must also have `qualification_review_required=0` and meet `MIN_LEAD_SCORE`; diagnostic opportunities are a separate tier and are visibly marked for human review. Telegram messages include the post link, extracted email/Google Doc/Form/DM/public-comment routes and the deterministic recommended action. Each provider response is normalised again by the worker before persistence; supplied total scores and notification flags are ignored. The database stores evidence quotes, classification, review/block reason, provider, model and prompt version for traceability.

## Date provenance

`post_date` continues to mean the original publication timestamp supplied by the source platform and is never populated from a Google result date. `date_eligibility_basis` identifies a verified Facebook timestamp (`facebook_timestamp`), a verified timestamp from another supported platform (`source_timestamp`), or provisional search-date provenance (`google_search_filter`); `date_confidence` is `high` or `provisional`. Search filter boundaries, exact search query, execution time, provider, provider result date and search country are stored separately.

## Tests and verification

```bash
pytest -q
python -m compileall -q leadfinder tests
```

The automated suite mocks external HTTP providers. It does not make live Serper, Groq, Gemini, Facebook, Goodreads, Reddit, Threads, Substack, Instagram or Telegram requests. Before deployment, validate configured API keys and quotas with the provider consoles and test against a copy of the deployment SQLite database.

## Known limitations

1. Google date operators are discovery filters, not proof of an original source-platform publication timestamp; provisional eligibility intentionally accepts some false positives.
2. Anonymous platform HTML and Reddit JSON may change, rate-limit, or withhold metadata. Goodreads/Threads/Instagram pages may return login interstitials, and the verifier deliberately leaves ambiguous accessibility pending.
3. Search providers can index stale, duplicated or irrelevant results. The six-platform allowlist does not mean every result is public, post-shaped or suitable; verification and manual review remain essential.
3. Search country is not evidence of the author's actual location.
4. A failed job after the configured retry limit requires operator review; the dashboard supports manual requeue only while the original eligible candidate text remains available.
5. The scheduler is a lightweight in-process loop and should run as one persistent service. It is not a distributed scheduler for multiple independent hosts sharing a network filesystem.
6. SQLite is intended for this single-host deployment model. Use a database designed for multi-host concurrency before scaling workers across machines.
7. Provider rate limits and availability remain external constraints. Batching reduces request count but does not guarantee that a provider will accept every batch.
8. The model-reported confidence value is a review signal, not a statistically calibrated probability of correctness. Thresholds should be monitored against a manually labelled sample of real posts.
9. Qualification evidence and rules reduce false positives but cannot guarantee perfect semantic judgement. Keep potential clients and borderline cases under human review, especially while collecting evaluation data.

## Version history

- **v0.4.0** — Expands public discovery and verification to Facebook, Goodreads, Reddit, Threads, Substack and Instagram; replaces the broad catalogue with 13 precision queries in five clusters; extracts public outreach pathways; adds a human-review diagnostic-opportunity notification tier; persists contact routes and suggested actions; exposes these in Telegram and the dashboard; adds additive SQLite migrations and regression coverage.
- **v0.3.10** — Computes deterministic evidence-backed scores; recovers short paraphrased quotes to verbatim source excerpts; persists score explanations and explicit review completion; exposes the score breakdown in the dashboard.
- **v0.3.9** — Hardens individual Facebook post verification; adds verbatim evidence quotes, evidence-bounded score normalisation, commercial-intent and free/negative/self-promotion safeguards, three lead classifications, confidence-aware notification gates, legacy manual-review migration, and qualification provider/model/prompt traceability.
- **v0.3.8** — Sorts the recent-leads table by original discovery time, displays local discovery timestamps and adds 25-lead server-side pagination with filtered totals.
- **v0.3.7** — Adds multiple Telegram notification recipients with per-recipient delivery tracking.
- **v0.3.6** — Adds 10 author pain-point searches as a separate query group.
- **v0.3.5** — Adds a responsive, token-protected operator dashboard; persistent manual search and batch requests; query/country selection; scheduler heartbeat and discovery history; queue pause/resume; failed-job retry; searchable lead review and activity audit.
- **v0.3.4** — Adds a durable SQLite qualification queue, five-candidate provider-agnostic batch qualification, Gemini and Groq structured-output adapters, retry/backoff and worker leases, 12:00/21:00 UTC discovery scheduling, five-minute qualification scheduling, queue status endpoint and notification retry handling.
- **v0.3.3** — Adds Google-assisted provisional date eligibility and search/date provenance while preserving public-access restrictions and the existing scoring rubric.
- **v0.3.2** — Original Facebook timestamps were mandatory for passing date eligibility; missing timestamps remained pending.

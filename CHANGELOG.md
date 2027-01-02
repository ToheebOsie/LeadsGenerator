# Changelog

## Unreleased — second audit fixes
- "I don't have the budget for an editor" and similar are no longer read as buying or payment signals.
- Past hires, "already found beta readers, now need an editor" and "unpaid leave" no longer block real requests.
- Goodreads replies are no longer captured after a `<br>` or `<img>` in the topic body.
- Threads, Instagram and Substack accept only post-shaped URLs. threads.com is supported.
- Reddit, Goodreads, Instagram and Threads URL variants share one identity.
- Temporary fetch errors no longer downgrade a passed lead; zero-score rechecks keep contact routes.
- The qualification worker uses the current time after a long search.
- Qualification policy 8: unsent alerts from older policies are held for review.

## v0.4.0 — Multi-platform precision discovery and outreach pathways
- Replaced the prior broad query catalogue with 13 search templates in five precision clusters: direct paid hiring, public Google Docs/Forms, explicit email/DM invitations, diagnostic/revision opportunities and Goodreads topics. Direct-hiring templates include negative exclusions for common editor advertising and unpaid-swap language.
- Added normalized HTTPS host allowlisting for Facebook, Goodreads, Reddit, Threads, Substack and Instagram, with early rejection of login/signup/search/tag utility paths.
- Preserved Facebook's existing strict public-post verification. Added conservative Goodreads topic parsing, Reddit public JSON verification (including UTC publication dates and best-effort public author-description inspection), and OG/article verification for Threads, Substack and Instagram. Login interstitials and missing dates remain pending.
- Added deterministic extraction of published email addresses, Google Docs/Forms links, explicit DM invitations and public Facebook/Goodreads comment routes. Profile description and search snippet text are used only for contact-route extraction, never AI buying-intent evidence.
- Added the separate `diagnostic_opportunity` tier. Qualified-paid criteria are unchanged; both alert tiers require a persisted actionable outreach path. Diagnostic alerts are labelled for human review and carry a deterministic recommended action.
- Extended the SQLite lead/job schema with additive migrations for contact context, extracted pathways and recommended actions; cleared temporary contact context after qualification while retaining extracted routes.
- Updated Telegram notifications and the dashboard to surface lead type, contact routes and recommended next actions. Bumped qualification policy version to 7.
- Added platform, query-config, outreach extraction, notification-gate and diagnostic-tier tests.
- Generalized high-confidence date provenance for non-Facebook source timestamps while retaining the legacy Facebook marker; a generic Reddit profile bio no longer counts as a post-specific DM invitation.


## Unreleased — Audit fixes
- Credentials are no longer logged or stored in error text; the Google CSE key is sent in a header.
- Qualification policy 6: advice is not a request; urgency, payment, location, idioms, service labels, confidence range and provider consistency; curly apostrophes, self-promotion, zero budgets, loose "need ... editor" matches, plain editor requests, scoped negations and "U.S.". Unsent alerts from older policies are held for review.
- Facebook URLs keep their post ID. Only the post description or first article is analysed. A sign-up bar no longer counts as a login wall. Known publication dates are kept.
- Shorter renewable discovery lock, per-query error isolation, attempt limit for crashed jobs, Telegram backoff, dashboard score panels stay open.

## v0.3.11 — Source-evidence fallback and zero-score recovery
- Fixed the remaining zero-score failure mode: if Gemini/Groq returns empty or unusable evidence quotes, the backend now searches the original post using the deterministic scoring patterns and stores only the exact source excerpt it found.
- Kept all commercial-intent, negative-request, free-exchange, self-promotion, confidence and notification safeguards in place; empty evidence cannot create a buying signal unless the original post contains the corresponding local pattern.
- Expanded evidence patterns for explicit budgets and documented problem language such as conflicting beta feedback.
- Added a token-protected dashboard action to requeue up to 500 completed zero-score reviews with saved source text. Existing scores are preserved until re-evaluation completes; requeued leads are blocked from notification while processing.
- Added queue-state visibility and periodic refresh so the dashboard displays “Recheck queued” / “Recalculating” rather than a stale zero while a re-review is active.
- Restored the actual dashboard stylesheet (v0.3.10 accidentally contained a duplicate of the JavaScript bundle in the `.css` file) and added score-inspector and requalification styles.
- Bumped the qualification policy/prompt version to 4 and added regression tests for empty model quotes, conservative fallback behaviour, old-score requeue and dashboard assets.

## v0.3.10 — Evidence-resolved deterministic scoring and score transparency
- Replaced dependence on model-supplied numeric component values with a deterministic rubric calculated from source-verified evidence. Providers can no longer zero a supported score or inflate an unsupported one.
- Added conservative quote resolution: punctuation/case-tolerant exact token matching and high-overlap lexical matching that returns only a verbatim excerpt sliced from the original post. Author-residence evidence still requires a direct match.
- Added a human-readable reason for every scored component, including why a zero or partial score was assigned.
- Persisted score explanations and an explicit AI qualification-completion timestamp through additive SQLite migrations.
- Distinguished AI review completion from commercial qualification outcome in the dashboard; numeric zero remains a completed score, not a missing score.
- Added expandable score breakdowns showing the six components, caps and source-evidence reasons.
- Added regression tests for paraphrased provider quotes, valid source evidence with a model score of zero, fabricated quotes with an inflated model score, target-market evidence strictness, database migration/persistence and API/dashboard output.

## v0.3.9 — Evidence-backed qualification hardening
- Tightened Facebook verification so only recognised individual-post permalink formats can pass; group/profile/collection pages are rejected and unknown URL forms remain pending.
- Re-normalised every provider result in the worker and ignored provider-supplied total scores and notification flags.
- Required exact source quotes for key judgement criteria; bounded each component score against its own verified evidence.
- Added conservative negative-request, free/unpaid exchange and editorial-service self-promotion safeguards, including paid beta/alpha reader advertising.
- Required semantically relevant evidence for urgency, affirmative payment evidence for willingness-to-pay points, and explicit author-residence evidence for target-market points.
- Validated score components as actual integers and confidence as an actual numeric value; malformed values cannot inflate qualification.
- Added qualified-lead, potential-client and not-qualified classifications; low-confidence and ambiguous commercial cases require review.
- Added a second database-level notification gate requiring qualified classification and no outstanding review flag.
- Migrated pre-policy qualifications to manual review without deleting leads or discovery records; added provider/model/prompt version traceability.
- Corrected the lead table label to distinguish search region from verified author residence.
- Expanded automated tests for negation, free exchanges, self-promotion, quote evidence, urgency, malformed scores, provider bypass attempts and notification gates.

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

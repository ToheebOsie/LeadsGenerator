(() => {
  const $ = (id) => document.getElementById(id);
  const state = { token: sessionStorage.getItem('sp_dashboard_token') || '', leadPage: 1, leadPageSize: 25, leadsLoaded: 0, leadTotal: 0, leadsRequestId: 0, refreshTimer: null, maxQueriesPerRun: 13, queryLabels: {} };
  const api = async (path, options = {}) => {
    const headers = { 'Content-Type': 'application/json', 'X-Admin-Token': state.token, ...(options.headers || {}) };
    const response = await fetch(path, { ...options, headers });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
    return body;
  };
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' }[ch]));
  const parseObject = (value) => {
    if (value && typeof value === 'object' && !Array.isArray(value)) return value;
    if (typeof value !== 'string' || !value.trim()) return {};
    try { const parsed = JSON.parse(value); return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}; }
    catch (_) { return {}; }
  };
  const scoreItems = [
    ['explicit_buying_intent', 'Buying intent', 30],
    ['service_fit', 'Service fit', 25],
    ['problem_specificity', 'Problem specificity', 15],
    ['willingness_to_pay', 'Willingness to pay', 15],
    ['readiness_urgency', 'Readiness / urgency', 10],
    ['target_market_fit', 'Target-market fit', 5],
  ];
  const outreachCell = (lead) => {
    const paths = parseObject(lead.outreach_pathways_json);
    const items = [];
    (Array.isArray(paths.emails) ? paths.emails : []).slice(0, 3).forEach((email) => {
      const value = String(email || '');
      if (/^[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}$/i.test(value)) {
        items.push(`<a href="mailto:${esc(value)}">${esc(value)}</a>`);
      }
    });
    (Array.isArray(paths.google_docs) ? paths.google_docs : []).slice(0, 3).forEach((url) => {
      const value = String(url || '');
      if (/^https?:\/\/(?:docs\.google\.com\/(?:document|forms)\/|forms\.gle\/)/i.test(value)) {
        items.push(`<a href="${esc(value)}" target="_blank" rel="noopener noreferrer">Google Doc/Form</a>`);
      }
    });
    if (paths.dm_invited) items.push('Explicit DM invitation');
    if (['facebook', 'goodreads'].includes(paths.public_comment_platform)) {
      items.push(`Public ${esc(paths.public_comment_platform)} comment`);
    }
    if (!items.length && !lead.has_actionable_pathway) return '';
    const routes = items.length ? items.join(' · ') : 'Actionable route recorded';
    const action = lead.recommended_action
      ? `<p class="lead-outreach-action">${esc(lead.recommended_action)}</p>` : '';
    return `<details class="lead-outreach"><summary>Outreach routes${items.length ? ` (${items.length})` : ''}</summary><div>${routes}${action}</div></details>`;
  };
  const scoreCell = (lead) => {
    if (lead.qualification_job_status === 'QUEUED' || lead.qualification_job_status === 'PROCESSING') {
      const label = lead.qualification_job_status === 'PROCESSING' ? 'Recalculating…' : 'Recheck queued';
      return `<span class="status-tag status-QUEUED">${label}</span>`;
    }
    if (lead.lead_score == null || !Number.isFinite(Number(lead.lead_score))) return '—';
    const score = Number(lead.lead_score);
    const breakdown = parseObject(lead.score_breakdown);
    const explanations = parseObject(lead.score_explanations);
    const rows = scoreItems.map(([key, label, max]) => {
      const value = Number.isFinite(Number(breakdown[key])) ? Number(breakdown[key]) : 0;
      const reason = explanations[key] || 'No explanation was stored for this historical qualification.';
      return `<div class="score-breakdown-item"><div class="score-breakdown-heading"><strong>${esc(label)}</strong><span>${esc(value)} / ${max}</span></div><p>${esc(reason)}</p></div>`;
    }).join('');
    return `<details class="score-inspector" data-lead="${esc(lead.id)}"><summary><strong>${esc(score)}</strong><span>View breakdown</span></summary><div class="score-inspector-panel"><div class="score-inspector-total">Evidence-backed score <strong>${esc(score)} / 100</strong></div>${rows}</div></details>`;
  };
  const dt = (value) => {
    if (!value) return '—';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? esc(value) : date.toLocaleString([], { dateStyle:'medium', timeStyle:'short' });
  };
  const dtFull = (value) => {
    if (!value) return '—';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? esc(value) : date.toLocaleString([], { dateStyle:'medium', timeStyle:'medium' });
  };
  const dtUTC = (value) => {
    if (!value) return '—';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? esc(value) : date.toLocaleString([], { dateStyle:'medium', timeStyle:'short', timeZone:'UTC' });
  };
  const toast = (message) => { $('toast').textContent = message; $('toast').classList.add('show'); setTimeout(() => $('toast').classList.remove('show'), 2800); };
  const setFeedback = (id, message, error = false) => { $(id).textContent = message || ''; $(id).classList.toggle('error', !!error); };
  const loadQueries = async () => {
    const data = await api('/admin/queries');
    state.maxQueriesPerRun = data.max_queries_per_run || data.default_query_limit || 13;
    const defaults = new Set(data.default_query_ids || data.queries.slice(0, state.maxQueriesPerRun).map((item) => item.id));
    state.queryLabels = Object.fromEntries(data.queries.map((item) => [item.id, item.name || item.category || 'Search']));
    const groups = new Map();
    data.queries.forEach((item) => {
      const key = item.group || 'configured';
      if (!groups.has(key)) groups.set(key, { label: item.group_label || 'Configured searches', items: [] });
      groups.get(key).items.push(item);
    });
    $('query-list').innerHTML = [...groups.values()].map((group) => `
      <section class="query-group"><div class="query-group-heading"><strong>${esc(group.label)}</strong><span>${group.items.length} searches</span></div>
      <div class="query-group-items">${group.items.map((item) => `<label class="query-option"><input type="checkbox" name="query-id" value="${esc(item.id)}" ${defaults.has(item.id) ? 'checked' : ''}><span><strong>${esc(item.id)} · ${esc(item.name || item.category || item.priority || 'Search')}</strong><small>${esc(item.query)}</small></span></label>`).join('')}</div></section>`).join('');
    $('query-limit-note').textContent = `Choose up to ${state.maxQueriesPerRun} queries per run. Scheduled searches continue using the first ${state.maxQueriesPerRun} configured queries. Increase SEARCH_QUERY_LIMIT to include more queries in scheduled runs.`;
    $('country-list').innerHTML = data.countries.map((country) => `<label class="country-option"><input type="checkbox" name="country" value="${esc(country)}" checked>${esc(country.toUpperCase())}</label>`).join('');
  };
  const loadOverview = async () => {
    const data = await api('/admin/overview');
    const q = data.qualification.queue;
    $('version').textContent = `v${data.version}`;
    $('last-updated').textContent = dt(data.now_utc);
    $('scheduler-pill').className = `pill ${data.scheduler.online ? 'good' : 'bad'}`;
    $('scheduler-pill').innerHTML = `<i></i> Scheduler ${data.scheduler.online ? 'online' : 'offline'}`;
    $('scheduler-last-seen').textContent = `Scheduler heartbeat · ${dt(data.scheduler.last_seen_at)}`;
    $('stat-queued').textContent = q.queued;
    $('stat-qualified').textContent = data.leads.qualified;
    $('stat-potential').textContent = data.leads.potential_clients || 0;
    $('stat-diagnostic').textContent = data.leads.diagnostic_opportunities || 0;
    $('stat-failed').textContent = q.failed;
    $('stat-total').textContent = data.leads.total;
    $('queue-queued').textContent = q.queued;
    $('queue-processing').textContent = q.processing;
    $('queue-completed').textContent = q.completed;
    $('queue-failed').textContent = q.failed;
    $('schedule-times').textContent = data.discovery.schedule_utc.join(' · ') + ' UTC';
    $('next-search').textContent = `Next · ${dtUTC(data.discovery.next_search_utc)} UTC`;
    const last = data.discovery.last_run;
    const runResult = last && last.result;
    $('last-search').textContent = last ? `${last.status} · ${dt(last.completed_at || last.started_at)}${runResult ? ` · ${runResult.discovered || 0} found / ${runResult.queued || 0} queued` : ''}` : 'No runs recorded';
    $('provider-model').textContent = `${data.qualification.provider} · ${data.qualification.model}`;
    $('batch-config').textContent = `${data.qualification.batch_size} candidates per request · every ${data.qualification.interval_minutes} minutes`;
    $('worker-state').className = `pill ${data.qualification.paused ? 'warn' : 'good'}`;
    $('worker-state').textContent = data.qualification.paused ? 'Paused' : 'Automatic';
    $('pause-worker').textContent = data.qualification.paused ? 'Resume automatic qualification' : 'Pause automatic qualification';
    $('pause-worker').dataset.paused = String(data.qualification.paused);
    renderRequests(data.recent_requests || []);
  };
  const renderRequests = (items) => {
    $('request-list').innerHTML = items.length ? items.map((item) => `<div class="request-item"><div><strong>#${esc(item.id)} · ${esc(item.action)}</strong><small>${esc(item.last_error || item.message || `Created ${dt(item.created_at)}`)}</small></div><span class="request-status ${esc(item.status)}">${esc(item.status)}</span></div>`).join('') : '<p class="muted small">No manual requests yet.</p>';
  };
  const loadFailed = async () => {
    const data = await api('/admin/jobs?status=FAILED&limit=50');
    $('failed-jobs').innerHTML = data.jobs.length ? data.jobs.map((job) => `<tr><td><a class="lead-title" target="_blank" rel="noopener" href="${esc(job.post_url)}">${esc(job.title || job.post_url)}</a><span class="lead-sub">${esc(job.post_url)}</span></td><td>${esc(job.attempt_count)}</td><td title="${esc(job.last_error)}">${esc((job.last_error || '—').slice(0,180))}</td><td>${dt(job.updated_at)}</td><td><button class="button button-outline retry-job" data-id="${esc(job.id)}">Retry</button></td></tr>`).join('') : '<tr><td colspan="5" class="empty-cell">No failed jobs. Nothing needs recovery.</td></tr>';
  };
  const loadLeads = async (reset = false) => {
    if (reset) state.leadPage = 1;
    const requestId = ++state.leadsRequestId;
    const offset = (state.leadPage - 1) * state.leadPageSize;
    const query = new URLSearchParams({ limit:String(state.leadPageSize), offset:String(offset) });
    const status = $('lead-status').value;
    const search = $('lead-search').value.trim();
    if (status) query.set('status', status);
    if (search) query.set('q', search);
    const data = await api(`/admin/leads?${query}`);
    if (requestId !== state.leadsRequestId) return;
    const html = data.leads.map((lead) => {
      const classification = lead.qualification_classification || (lead.lead_score == null ? 'awaiting_analysis' : 'manual_review');
      const labels = { qualified_lead:'Qualified lead', diagnostic_opportunity:'Diagnostic opportunity', potential_client:'Potential client', not_qualified:'Not qualified', manual_review:'Manual review', awaiting_analysis:'Awaiting analysis' };
      const blockReason = lead.qualification_block_reason || (lead.qualification_review_required ? 'Human review required' : '');
      const reviewCompleted = lead.qualification_review_status === 'completed' || Boolean(lead.qualification_completed_at);
      const reviewCell = lead.qualification_job_status === 'PROCESSING'
        ? '<span class="status-tag status-QUEUED">Rechecking</span>'
        : lead.qualification_job_status === 'QUEUED'
          ? '<span class="status-tag status-QUEUED">Recheck queued</span>'
          : reviewCompleted
            ? `<span class="status-tag review-completed" title="AI qualification completed ${esc(dtFull(lead.qualification_completed_at))}">Completed</span>`
            : '<span class="status-tag review-pending">Not reviewed</span>';
      return `<tr><td><a class="lead-title" target="_blank" rel="noopener" href="${esc(lead.post_url)}">${esc(lead.title || lead.post_url)}</a><span class="lead-sub">${esc(lead.post_url)}</span></td><td><time datetime="${esc(lead.discovered_at || lead.first_seen_at || '')}">${dtFull(lead.discovered_at || lead.first_seen_at)}</time></td><td title="Search region, not verified author residence">${esc((lead.search_country || lead.source_country || '—').toUpperCase())} / ${esc(lead.query_id ? `${lead.query_id} · ${state.queryLabels[lead.query_id] || 'Search'}` : '—')}</td><td><span class="status-tag status-${esc(lead.status)}">${esc(lead.status)}</span></td><td>${reviewCell}</td><td title="${esc(blockReason)}"><span class="status-tag qualification-${esc(classification)}">${esc(labels[classification] || classification)}</span>${lead.qualification_review_required ? '<span class="lead-sub">Review required</span>' : ''}${outreachCell(lead)}</td><td>${scoreCell(lead)}</td><td>${esc(lead.intent || '—')}</td><td>${esc(lead.date_confidence || lead.date_eligibility_basis || '—')}</td></tr>`;
    }).join('');
    const openScores = new Set([...document.querySelectorAll('.score-inspector[open]')].map((el) => el.dataset.lead));
    $('lead-rows').innerHTML = html || '<tr><td colspan="9" class="empty-cell">No matching leads.</td></tr>';
    document.querySelectorAll('.score-inspector').forEach((el) => { el.open = openScores.has(el.dataset.lead); });
    state.leadsLoaded = data.leads.length;
    state.leadTotal = Number(data.total ?? data.leads.length);
    const pageCount = Math.max(1, Math.ceil(state.leadTotal / state.leadPageSize));
    const first = state.leadTotal === 0 ? 0 : offset + 1;
    const last = Math.min(offset + data.leads.length, state.leadTotal);
    $('lead-count').textContent = `Showing ${first.toLocaleString()}–${last.toLocaleString()} of ${state.leadTotal.toLocaleString()} leads`;
    $('lead-page-info').textContent = `Page ${state.leadPage} of ${pageCount}`;
    $('lead-prev').disabled = state.leadPage <= 1;
    $('lead-next').disabled = state.leadPage >= pageCount || data.leads.length === 0;
  };
  const loadActivity = async () => {
    const data = await api('/admin/activity?limit=35');
    $('activity-list').innerHTML = data.activity.length ? data.activity.map((item) => `<div class="activity-item"><div class="activity-time">${dt(item.created_at)}</div><div><div class="activity-message">${esc(item.message)}</div><div class="activity-detail">${esc(item.event)} · ${esc(item.level)}</div></div></div>`).join('') : '<p class="muted small">No activity recorded yet.</p>';
  };
  const refresh = async () => {
    if (!state.token) return;
    try {
      await Promise.all([loadOverview(), loadFailed(), loadActivity(), loadLeads()]);
      $('dashboard-content').hidden = false; $('auth-panel').hidden = true;
    } catch (error) {
      if (/token|dashboard access/i.test(error.message) || error.message.includes('401')) {
        sessionStorage.removeItem('sp_dashboard_token'); state.token = ''; $('dashboard-content').hidden = true; $('auth-panel').hidden = false;
      }
      toast(error.message);
    }
  };
  const connect = async (token) => {
    state.token = token.trim();
    sessionStorage.setItem('sp_dashboard_token', state.token);
    try {
      await loadQueries();
      await refresh();
      if (!state.token) throw new Error('Could not authenticate with the dashboard token.');
      $('auth-error').textContent = '';
      if (state.refreshTimer) clearInterval(state.refreshTimer);
      state.refreshTimer = setInterval(refresh, 15000);
    } catch (error) {
      $('auth-error').textContent = error.message;
      sessionStorage.removeItem('sp_dashboard_token'); state.token = '';
    }
  };
  $('auth-form').addEventListener('submit', (event) => { event.preventDefault(); connect($('token-input').value); });
  $('refresh-button').addEventListener('click', refresh);
  $('select-all-queries').addEventListener('click', () => document.querySelectorAll('[name="query-id"]').forEach((el, index) => { el.checked = index < state.maxQueriesPerRun; }));
  $('clear-queries').addEventListener('click', () => document.querySelectorAll('[name="query-id"]').forEach((el) => { el.checked = false; }));
  $('query-list').addEventListener('change', (event) => {
    if (event.target.name !== 'query-id' || !event.target.checked) return;
    const selected = document.querySelectorAll('[name="query-id"]:checked').length;
    if (selected > state.maxQueriesPerRun) {
      event.target.checked = false;
      setFeedback('search-feedback', `This run is limited to ${state.maxQueriesPerRun} queries. Clear some selections or increase SEARCH_QUERY_LIMIT.`, true);
    }
  });
  $('run-search').addEventListener('click', async () => {
    const query_ids = [...document.querySelectorAll('[name="query-id"]:checked')].map((el) => el.value);
    const countries = [...document.querySelectorAll('[name="country"]:checked')].map((el) => el.value);
    if (!query_ids.length || !countries.length) return setFeedback('search-feedback', 'Select at least one query and country.', true);
    if (query_ids.length > state.maxQueriesPerRun) return setFeedback('search-feedback', `Select no more than ${state.maxQueriesPerRun} queries per run.`, true);
    $('run-search').disabled = true; setFeedback('search-feedback', 'Submitting manual search…');
    try { const result = await api('/admin/search', { method:'POST', body:JSON.stringify({ query_ids, countries }) }); setFeedback('search-feedback', `Request #${result.request_id} queued. The scheduler will run it.`); toast('Manual search queued'); await refresh(); }
    catch (error) { setFeedback('search-feedback', error.message, true); }
    finally { $('run-search').disabled = false; }
  });
  $('process-batch').addEventListener('click', async () => {
    $('process-batch').disabled = true; setFeedback('worker-feedback', 'Queueing one manual batch…');
    try { const result = await api('/admin/queue/process', { method:'POST', body:'{}' }); setFeedback('worker-feedback', `Request #${result.request_id} queued.`); toast('Manual batch queued'); await refresh(); }
    catch (error) { setFeedback('worker-feedback', error.message, true); }
    finally { $('process-batch').disabled = false; }
  });
  $('pause-worker').addEventListener('click', async () => {
    const paused = $('pause-worker').dataset.paused === 'true';
    const action = paused ? 'resume' : 'pause';
    try { await api(`/admin/qualification/${action}`, { method:'POST', body:'{}' }); toast(paused ? 'Automatic qualification resumed' : 'Automatic qualification paused'); await refresh(); }
    catch (error) { toast(error.message); }
  });
  $('failed-jobs').addEventListener('click', async (event) => {
    const button = event.target.closest('.retry-job'); if (!button) return;
    button.disabled = true;
    try { await api(`/admin/jobs/${button.dataset.id}/retry`, { method:'POST', body:'{}' }); toast(`Job ${button.dataset.id} requeued`); await loadFailed(); await loadOverview(); }
    catch (error) { toast(error.message); button.disabled = false; }
  });
  $('refresh-failed').addEventListener('click', loadFailed);
  $('refresh-activity').addEventListener('click', loadActivity);
  $('requalify-zero-scores').addEventListener('click', async () => {
    const confirmed = window.confirm('Queue up to 500 completed, zero-score, publicly verified leads with saved source text for a fresh AI review? Existing scores will remain stored until each review finishes. Provider usage may increase; newly qualified results can also trigger Telegram alerts.');
    if (!confirmed) return;
    const button = $('requalify-zero-scores');
    button.disabled = true;
    try {
      const result = await api('/admin/leads/requalify-zero-scores', { method:'POST', body:'{}' });
      toast(result.message || `${result.queued || 0} reviews queued`);
      await Promise.all([loadLeads(true), loadOverview(), loadActivity()]);
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
    }
  });
  $('lead-status').addEventListener('change', () => loadLeads(true));
  let searchDebounce;
  $('lead-search').addEventListener('input', () => { clearTimeout(searchDebounce); searchDebounce = setTimeout(() => loadLeads(true), 350); });
  $('lead-prev').addEventListener('click', () => { if (state.leadPage > 1) { state.leadPage -= 1; loadLeads(); } });
  $('lead-next').addEventListener('click', () => { if (state.leadPage * state.leadPageSize < state.leadTotal) { state.leadPage += 1; loadLeads(); } });

  if (state.token) connect(state.token);
})();

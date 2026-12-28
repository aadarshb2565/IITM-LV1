/* Incident intelligence UI.
 * Untrusted content is rendered with textContent; technical records stay collapsed.
 */
'use strict';

const app = document.getElementById('app');
const navOverview = document.querySelector('[data-nav="overview"]');
const crumb = document.getElementById('crumb');
const refreshBtn = document.getElementById('refresh-btn');

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = String(value);
    else if (key === 'href' || key === 'id' || key === 'title' || key === 'target' || key === 'rel' || key === 'type' || key === 'placeholder' || key === 'value' || key === 'open') node.setAttribute(key, String(value));
    else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function sentence(value) {
  const s = String(value ?? '').replace(/_/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase();
  return s ? s[0].toUpperCase() + s.slice(1) : '—';
}

function titleFromAlert(value) {
  return sentence(String(value ?? '').replace(/([a-z0-9])([A-Z])/g, '$1 $2'));
}

function badgeClass(value) {
  const k = String(value ?? '').toLowerCase();
  if (['real', 'diagnosed', 'supports', 'ok'].includes(k)) return 'diagnosed';
  if (['false_alarm', 'inconclusive', 'unavailable'].includes(k)) return 'inconclusive';
  if (['uncertain', 'failed', 'refutes', 'critical', 'high'].includes(k)) return 'failed';
  if (['medium'].includes(k)) return 'medium';
  return 'neutral';
}

function pill(value, label = null) {
  return el('span', { class: `pill ${badgeClass(value)}`, text: label ?? sentence(value) });
}

function confBar(value) {
  const pct = Math.max(0, Math.min(100, Math.round(Number(value || 0) * 100)));
  return el('span', { class: 'nowrap' },
    el('span', { class: 'conf-bar' }, el('span', { style: `width:${pct}%` })),
    el('span', { class: 'conf-num', text: (pct / 100).toFixed(3) })
  );
}

function confidenceBand(value) {
  const v = Number(value || 0);
  if (v >= 0.7) return 'High';
  if (v >= 0.45) return 'Medium';
  return 'Low';
}

function diagnosedReal(rep, top) {
  return Boolean(rep && rep.status === 'DIAGNOSED' && rep.verdict === 'REAL' && top && top.hypothesis_id !== 'H_UNKNOWN');
}

function shortTime(ts) {
  if (!ts) return '—';
  const s = String(ts).replace(' ', 'T');
  return s.length >= 19 ? s.slice(0, 19).replace('T', ' ') + ' UTC' : s;
}

function jsonBlock(obj) {
  return el('pre', { class: 'raw-json', text: JSON.stringify(obj, null, 2) });
}

function card(title, body, headRight = null, hint = null) {
  const head = el('div', { class: 'card-head' }, el('h2', { text: title }),
    hint ? el('span', { class: 'hint', text: hint }) : null, headRight);
  return el('section', { class: 'card' }, head, el('div', { class: 'card-body' }, body));
}

/* ---------- UI auth (bearer token, session-side only, no accounts) ---------- */

const AUTH_TOKEN_KEY = 'ii_auth_token';

function getAuthToken() {
  return sessionStorage.getItem(AUTH_TOKEN_KEY) || '';
}

function setAuthToken(token) {
  if (token) sessionStorage.setItem(AUTH_TOKEN_KEY, token);
  else sessionStorage.removeItem(AUTH_TOKEN_KEY);
}

function renderLogin() {
  const body = el('div', {},
    el('h2', { text: 'Sign in' }),
    el('p', { class: 'cell-muted', text: 'Enter the investigator API bearer token to access the dashboard.' }),
    el('div', { class: 'card', style: 'max-width:420px; margin:0 auto' },
      el('div', { class: 'card-body', style: 'padding:16px' },
        el('label', { class: 'kv-label', text: 'API bearer token' }),
        el('input', {
          id: 'auth-token-input',
          class: 'input',
          type: 'password',
          placeholder: 'Bearer token',
          autocomplete: 'current-password',
        }),
        el('div', { style: 'margin-top:12px; display:flex; gap:8px' },
          el('button', { class: 'btn', id: 'auth-login-btn', text: 'Unlock dashboard' }),
          el('button', { class: 'btn', id: 'auth-cancel-btn', text: 'Cancel', type: 'button', style: 'background:transparent; border-color:transparent; color:var(--muted)' }),
        ),
        el('div', { id: 'auth-error', class: 'cell-muted', style: 'margin-top:8px; color:var(--red); display:none' },
          'Invalid token.'
        ),
      )
    ),
    el('p', { class: 'cell-muted', style: 'margin-top:10px; font-size:11.5px' },
      'Token is kept session-only (sessionStorage). No accounts are stored; the agent still never applies changes.'
    )
  );
  app.replaceChildren(
    el('div', { class: 'page-head' },
      el('div', {}, el('h1', { text: 'Incident Intelligence · Advisor' })),
    ),
    el('section', { class: 'card' },
      el('div', { class: 'card-head' }, el('h2', { text: 'Sign in' })),
      el('div', { class: 'card-body' }, body)
    )
  );
  const input = document.getElementById('auth-token-input');
  const error = document.getElementById('auth-error');
  const loginBtn = document.getElementById('auth-login-btn');
  const cancelBtn = document.getElementById('auth-cancel-btn');
  const tryLogin = () => {
    const token = input.value.trim();
    if (!token) { error.style.display = 'block'; input.focus(); return; }
    setAuthToken(token);
    error.style.display = 'none';
    route();
  };
  loginBtn.onclick = tryLogin;
  cancelBtn.onclick = () => { input.value = ''; error.style.display = 'none'; input.focus(); };
  input.onkeypress = (e) => { if (e.key === 'Enter') tryLogin(); };
  input.focus();
}

function requireAuth() {
  return !!getAuthToken();
}

function clearSessionAndLogin() {
  clearAuthToken();
  renderLogin();
}

/* ---------- API ---------- */

async function api(path) {
  const headers = { Accept: 'application/json' };
  const token = getAuthToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const r = await fetch(path, { headers });
  if (r.status === 401) {
    clearSessionAndLogin();
    throw new Error('unauthorized');
  }
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.json();
}

function flashEvidence(eid) {
  const details = document.querySelector('details.technical');
  if (details && !details.open) details.open = true;
  const target = document.getElementById(`tech-ev-${eid}`);
  if (!target) return;
  target.scrollIntoView({ behavior: 'smooth', block: 'center' });
  target.classList.add('flash');
  setTimeout(() => target.classList.remove('flash'), 2200);
}

function evidenceChip(eid) {
  return el('a', {
    class: 'chip', href: `#tech-ev-${eid}`, text: eid,
    onclick: (e) => { e.preventDefault(); flashEvidence(eid); },
  });
}

const SOURCE_LABELS = {
  airflow: 'Airflow',
  change_log: 'Change log',
  code_repository: 'Code repository',
  investigator: 'Detection',
  loki: 'Logs',
  prometheus: 'Metrics',
  warehouse: 'Warehouse',
};
const KIND_LABELS = {
  change_correlation: 'Change',
  code_diff_correlation: 'Code change',
  data_quality_failure: 'Data quality',
  dependency_health_failure: 'Dependency',
  detection: 'Signal summary',
  detection_signals: 'Current signals',
  freshness_breach: 'Freshness',
  log_absence_when_expected: 'Missing logs',
  log_pattern: 'Log entries',
  metric_anomaly: 'Metric anomaly',
  metric_baseline_deviation: 'Metric deviation',
  resource_saturation: 'Resource usage',
  schema_diff: 'Schema',
  task_failure: 'Task runs',
  task_run_history: 'Task runs',
  temporal_order: 'Timeline',
  triage_snapshot: 'Topology',
};

function evidenceLabel(ev) {
  return KIND_LABELS[ev.kind] || SOURCE_LABELS[ev.source] || sentence(ev.kind || ev.source || 'Evidence');
}

/* ---------- Overview ---------- */

function renderOverview(data) {
  navOverview.classList.add('active');
  if (crumb) crumb.textContent = 'Overview';
  const items = data.items || [];
  const reports = items.map((i) => i.report).filter(Boolean);
  const counts = (key, val) => reports.filter((r) => r[key] === val).length;
  const awaiting = reports.filter((r) => (r.approval_package || {}).status === 'AWAITING_HUMAN_APPROVAL').length;
  const fallbackCount = reports.filter((r) => r.llm_fallback).length;

  app.replaceChildren(
    el('div', { class: 'page-head' },
      el('div', {}, el('h1', { text: 'Incidents' }),
        el('p', { class: 'sub', text: 'Detection and diagnosis, remediation recommendations, and approval status.' }))
    ),
    el('section', { class: 'kpis' },
      el('div', { class: 'kpi' }, el('div', { class: 'kpi-label', text: 'Incidents' }), el('div', { class: 'kpi-value', text: String(items.length) }), el('div', { class: 'kpi-sub', text: 'Deduplicated alerts' })),
      el('div', { class: 'kpi' }, el('div', { class: 'kpi-label', text: 'Diagnosed' }), el('div', { class: 'kpi-value', text: String(counts('status', 'DIAGNOSED')) }), el('div', { class: 'kpi-sub', text: 'Real fault or false alarm' })),
      el('div', { class: 'kpi' }, el('div', { class: 'kpi-label', text: 'False alarms' }), el('div', { class: 'kpi-value', text: String(counts('verdict', 'FALSE_ALARM')) }), el('div', { class: 'kpi-sub', text: 'Transient alerts' })),
      el('div', { class: 'kpi' }, el('div', { class: 'kpi-label', text: 'Inconclusive' }), el('div', { class: 'kpi-value', text: String(counts('status', 'INCONCLUSIVE')) }), el('div', { class: 'kpi-sub', text: 'No conclusion' })),
      el('div', { class: 'kpi' }, el('div', { class: 'kpi-label', text: 'Awaiting approval' }), el('div', { class: 'kpi-value', text: String(awaiting) }), el('div', { class: 'kpi-sub', text: 'Human review required' }))
    ),
    ...(fallbackCount ? [el('div', { class: 'fallback-notice' },
      el('strong', { text: `Rule-based fallback used in ${fallbackCount} incident${fallbackCount === 1 ? '' : 's'}` }),
      el('span', { text: 'Those reports were produced by deterministic rules, not a live AI diagnosis. See the Diagnosis source column and incident trace.' })
    )] : [])
  );

  const search = el('input', { class: 'input', type: 'search', placeholder: 'Search title, component, domain…' });
  const verdictFilter = el('select', { class: 'select' },
    el('option', { value: '', text: 'All verdicts' }),
    ...['REAL', 'FALSE_ALARM', 'UNCERTAIN', 'INCONCLUSIVE'].map((v) => el('option', { value: v, text: sentence(v) }))
  );
  const statusFilter = el('select', { class: 'select' },
    el('option', { value: '', text: 'All statuses' }),
    ...['DIAGNOSED', 'INCONCLUSIVE', 'FAILED', 'PENDING'].map((v) => el('option', { value: v, text: sentence(v) }))
  );
  const countLabel = el('span', { class: 'count-label' });

  const tbody = el('tbody');
  const rowFor = (item) => {
    const rep = item.report || {};
    const inc = item.incident || item;
    const top = (rep.hypotheses || []).find((h) => h.hypothesis_id === rep.top_hypothesis_id);
    const title = titleFromAlert(rep.title || inc.title || inc.incident_id);
    const status = rep.status || inc.state || 'PENDING';
    return el('tr', { class: 'clickable', onclick: () => navigate(`/ui/incidents/${encodeURIComponent(inc.incident_id)}`) },
      el('td', {}, rep.approval_package
        ? el('span', { class: 'pill pending', text: 'Awaiting human approval' })
        : pill(status)),
      el('td', { class: 'cell-title', text: title, title: title }),
      el('td', {}, rep.verdict ? pill(rep.verdict) : '—'),
      el('td', {}, rep.confidence !== undefined ? el('span', { text: confidenceBand(rep.confidence) }) : '—'),
      el('td', {}, rep.severity ? pill(rep.severity) : '—'),
      el('td', { class: 'cell-muted', text: diagnosedReal(rep, top) ? (top.component || '—') : '—' }),
      el('td', {}, rep.llm_fallback
        ? el('span', { class: 'pill fallback', text: 'Rule-based fallback' })
        : rep.status ? el('span', { class: 'pill tag', text: 'AI' }) : '—'),
      el('td', { class: 'cell-muted nowrap', text: shortTime(rep.generated_at || inc.updated_at) })
    );
  };

  const redraw = () => {
    const q = search.value.trim().toLowerCase();
    const vf = verdictFilter.value;
    const sf = statusFilter.value;
    const rows = items.filter((i) => {
      const rep = i.report || {};
      const inc = i.incident || i;
      if (vf && rep.verdict !== vf) return false;
      if (sf && (rep.status || inc.state) !== sf) return false;
      if (!q) return true;
      const hay = JSON.stringify([inc.incident_id, rep.title, inc.title, rep.verdict, rep.status, rep.failure_domains,
        rep.top, (rep.hypotheses || []).map((h) => [h.component, h.failure_domain, h.mechanism])]).toLowerCase();
      return hay.includes(q);
    });
    tbody.replaceChildren(...(rows.length ? rows.map(rowFor) : [el('tr', {}, el('td', { colspan: '8', class: 'empty', text: 'No incidents match the current filter.' }))]));
    countLabel.textContent = `${rows.length} of ${items.length} incidents`;
  };
  search.addEventListener('input', redraw);
  verdictFilter.addEventListener('change', redraw);
  statusFilter.addEventListener('change', redraw);
  redraw();

  app.append(
    el('section', { class: 'card' },
      el('div', { class: 'card-head' }, el('h2', { text: 'Incidents' }), el('span', { class: 'hint', text: 'Select an incident for details' })),
      el('div', { class: 'card-body' },
        el('div', { class: 'toolbar' }, search, verdictFilter, statusFilter, countLabel),
        el('div', { class: 'table-wrap' },
          el('table', {},
            el('thead', {}, el('tr', {},
              ...['Status', 'Title', 'Verdict', 'Confidence', 'Severity', 'Component', 'Diagnosis source', 'Generated'].map((h) => el('th', { text: h }))
            )),
            tbody
          )
        )
      )
    )
  );
}

/* ---------- Incident page ---------- */

function renderEvidenceList(evidence) {
  if (!evidence.length) return el('p', { class: 'cell-muted', text: 'No evidence collected.' });
  return el('div', { class: 'evidence-list' }, evidence.map((ev) =>
    el('div', { class: 'evidence-row' },
      el('div', { class: 'evidence-label', text: evidenceLabel(ev) }),
      el('div', { class: 'evidence-summary', text: ev.summary || '' }),
      el('div', { class: 'evidence-time', text: shortTime(ev.collected_at) })
    )
  ));
}

function renderTechnicalDetails(rep, trace, audit) {
  const hypotheses = rep.hypotheses || [];
  const checkDecisions = ((trace && trace.decision_trace) || []).filter((c) => c.step === 'check');
  const evidence = rep.evidence || [];
  const timeline = rep.timeline || [];
  const run = (trace && trace.run) || (rep && rep.run_metadata) || {};

  const hypTable = el('div', { class: 'table-wrap' }, el('table', {},
    el('thead', {}, el('tr', {}, ...['Hypothesis', 'Component', 'Domain', 'Score', 'Confidence', 'Status'].map((h) => el('th', { text: h })))),
    el('tbody', {}, hypotheses.map((h) => el('tr', {},
      el('td', { class: 'mono', text: h.hypothesis_id }),
      el('td', { text: h.component || '—' }),
      el('td', { class: 'cell-muted', text: h.failure_domain || '—' }),
      el('td', { class: 'mono', text: Number(h.score || 0).toFixed(3) }),
      el('td', { class: 'mono', text: Number(h.confidence || 0).toFixed(3) }),
      el('td', {}, h.rejected ? pill('neutral', 'Rejected') : (h.hypothesis_id === rep.top_hypothesis_id ? pill('ok', 'Top') : '—'))
    )))
  ));

  const checkTable = checkDecisions.length
    ? el('div', { class: 'table-wrap', style: 'margin-top:14px' }, el('table', {},
        el('thead', {}, el('tr', {}, ...['Hypothesis', 'Check', 'Result', 'Weight', 'Detail'].map((h) => el('th', { text: h })))),
        el('tbody', {}, checkDecisions.map((c) => el('tr', {},
          el('td', { class: 'mono', text: c.hypothesis_id || '—' }),
          el('td', { class: 'mono', text: c.check_type || '—' }),
          el('td', {}, pill(c.status)),
          el('td', { class: 'mono', text: c.weight_value !== undefined && c.weight_value !== null ? String(c.weight_value) : '—' }),
          el('td', { class: 'cell-muted' }, c.summary ? el('span', { text: c.summary + ' ' }) : null, (c.evidence_ids || []).map(evidenceChip))
        )))
      ))
    : null;

  const evRecords = el('div', {}, evidence.map((e) =>
    el('div', { class: 'ev-item', id: `tech-ev-${e.evidence_id}` },
      el('div', { class: 'ev-head' },
        el('span', { class: 'ev-id', text: e.evidence_id }),
        el('span', { class: 'pill source', text: e.source || '—' }),
        el('span', { class: 'pill neutral', text: sentence(e.kind || 'Evidence') }),
        el('span', { class: 'cell-muted', text: shortTime(e.collected_at) })
      ),
      el('div', { class: 'ev-summary', text: e.summary || '' }),
      e.query ? el('div', { class: 'ev-query', text: `query: ${e.query}` }) : null,
      e.value !== undefined && e.value !== null ? el('div', { class: 'ev-value', text: JSON.stringify(e.value, null, 2) }) : null
    )
  ));

  const timelineRows = timeline.length
    ? el('div', {}, timeline.map((t) => el('div', { class: 'timeline-item' },
        el('span', { class: 'timeline-ts', text: shortTime(t.timestamp) }),
        el('span', { class: 'cell-muted', text: sentence(t.source || 'event') }),
        el('span', { class: 'timeline-event', text: t.event || '' }, (t.evidence_ids || []).map(evidenceChip))
      )))
    : el('p', { class: 'cell-muted', text: 'No timeline events recorded.' });

  const missing = rep.missing_evidence || [];
  const missingList = missing.length
    ? card('Missing evidence', el('ul', { class: 'clean-list' }, missing.map((m) => el('li', { text: m }))), null, `${missing.length} items`)
    : null;

  return el('details', { class: 'technical card' },
    el('summary', { text: 'Technical details' }),
    el('div', { class: 'technical-body' },
      card('Hypotheses and scores', el('div', {}, hypTable, checkTable), null, rep.confidence_label ? `Top: ${rep.top_hypothesis_id || '—'} · ${rep.confidence_label}` : `Top: ${rep.top_hypothesis_id || '—'}`),
      missingList,
      card('Evidence records', evRecords, null, `${evidence.length} records`),
      card('Timeline', timelineRows, null, `${timeline.length} events`),
      renderTrace(trace, audit),
      Object.keys(run).length ? card('Run metadata', jsonBlock(run)) : null
    )
  );
}

function renderTrace(trace, audit) {
  const decisions = trace && trace.decision_trace ? trace.decision_trace : [];
  const tools = trace && trace.tool_calls ? trace.tool_calls : [];
  const llms = trace && trace.llm_calls ? trace.llm_calls : [];
  const auditItems = Array.isArray(audit) ? audit : (audit && audit.items ? audit.items : []);
  const tabsBar = el('div', { class: 'tabs' });
  const body = el('div', { class: 'card-body' });
  const tabs = [
    { label: 'Decisions', badge: decisions.length, render: () => decisions.length
      ? el('div', {}, decisions.map((d) => el('details', { class: 'trace-row' },
          el('summary', {},
            el('span', { class: 'pill source', text: sentence(d.step || 'step') }),
            d.hypothesis_id ? el('span', { class: 'mono', text: d.hypothesis_id }) : null,
            d.check_type ? el('span', { class: 'mono cell-muted', text: d.check_type }) : null,
            d.status ? pill(d.status) : null,
            el('span', { class: 'trace-msg', text: typeof d.summary === 'string' ? d.summary : (typeof d.result?.summary === 'string' ? d.result.summary : '') })
          ),
          jsonBlock(d)
        )))
      : el('p', { class: 'cell-muted', text: 'No decision steps recorded.' }) },
    { label: 'Tool calls', badge: tools.length, render: () => tools.length
      ? el('div', {}, tools.map((t) => el('details', { class: 'trace-row' },
          el('summary', {},
            el('span', { class: 'pill source', text: t.tool || 'tool' }),
            el('span', { class: 'trace-msg', text: t.result_summary || '' }),
            el('span', { class: 'cell-muted nowrap', text: t.duration_ms !== undefined ? `${t.duration_ms} ms` : '' }),
            el('span', { class: 'cell-muted nowrap', text: shortTime(t.timestamp) })
          ),
          jsonBlock(t)
        )))
      : el('p', { class: 'cell-muted', text: 'No tool calls recorded.' }) },
    { label: 'LLM calls', badge: llms.length, render: () => llms.length
      ? el('div', {}, llms.map((l) => el('details', { class: 'trace-row' },
          el('summary', {},
            el('span', { class: 'pill tag', text: `${l.provider || '?'}:${l.model || '?'}` }),
            el('span', { class: 'cell-muted', text: l.purpose || '' }),
            l.purpose === 'propose_hypotheses_fallback' ? el('span', { class: 'pill fallback', text: 'rule-based fallback' }) : null,
            el('span', { class: 'cell-muted', text: `prompt ${l.prompt_version || '—'}` }),
            l.status ? pill(l.status) : null
          ),
          jsonBlock(l)
        )))
      : el('p', { class: 'cell-muted', text: 'No LLM calls recorded.' }) },
    { label: 'Audit data', badge: auditItems.length, render: () => auditItems.length
      ? el('div', {}, auditItems.map((a) => el('details', { class: 'trace-row' },
          el('summary', {},
            el('span', { class: 'pill source', text: sentence(a.kind || 'event') }),
            el('span', { class: 'cell-muted nowrap', text: shortTime(a.ts) })
          ),
          jsonBlock(a.payload || a)
        )))
      : el('p', { class: 'cell-muted', text: 'No audit events recorded.' }) },
  ];
  let active = 0;
  const select = (idx) => {
    active = idx;
    tabsBar.replaceChildren(...tabs.map((t, i) => el('button', {
      class: `tab ${i === active ? 'active' : ''}`,
      onclick: () => select(i),
    }, t.label, el('span', { class: 'badge', text: String(t.badge) }))));
    body.replaceChildren(tabs[active].render());
  };
  select(0);
  return el('section', { class: 'card' },
    el('div', { class: 'card-head' }, el('h2', { text: 'Reasoning trace' })),
    tabsBar, body
  );
}

function bulletList(items, fallback = 'Unknown.') {
  const arr = (items || []).filter(Boolean);
  if (!arr.length) return el('p', { class: 'cell-muted', text: fallback });
  return el('ul', { class: 'clean-list' }, arr.map((item) => el('li', { text: item })));
}

function sectionBlock(title, body, headRight = null) {
  return el('section', { class: 'card section' },
    el('div', { class: 'card-head' }, el('h2', { text: title }), headRight),
    el('div', { class: 'card-body' }, body)
  );
}

function renderDiagnosis(rep, top, diagnosed) {
  const band = confidenceBand(rep.confidence);
  const fields = [
    ['Likely cause', diagnosed ? top.mechanism : 'Not identified'],
    ['Affected component', diagnosed ? (top.component || 'Not identified') : 'Not identified'],
    ['Confidence', el('span', { class: `conf-band ${band.toLowerCase()}`, text: band })],
  ];
  return sectionBlock('Diagnosis',
    el('div', {},
      el('div', { class: 'lead-grid' }, fields.map(([label, value]) =>
        el('div', { class: 'lead-item' },
          el('div', { class: 'lead-label', text: label }),
          el('div', { class: 'lead-value' }, value instanceof Node ? value : document.createTextNode(String(value)))
        )
      )),
      (rep.recommended_next_checks || []).length
        ? el('div', { class: 'next-check' },
            el('span', { class: 'lead-label', text: 'Suggested next check' }),
            el('div', { class: 'lead-value', text: rep.recommended_next_checks[0] })
          )
        : null,
      sectionSubhead('Evidence'),
      renderEvidenceList(rep.evidence || [])
    )
  );
}

function sectionSubhead(label) {
  return el('div', { class: 'subhead', text: label });
}

function labelValueRows(rows) {
  return el('div', { class: 'kv-list' }, rows.map(([label, value]) =>
    el('div', { class: 'kv-row' },
      el('div', { class: 'kv-label', text: label }),
      el('div', { class: 'kv-value' }, value instanceof Node ? value : document.createTextNode(String(value ?? 'Unknown.')))
    )
  ));
}

function changeTypeBadge(change) {
  const ct = String(change.change_type || 'investigation').toLowerCase();
  let label = sentence(ct);
  let kind = 'neutral';
  if (ct === 'manual_step') { label = 'Human action required'; kind = 'pending'; }
  else if (ct === 'code_revert') { kind = 'diagnosed'; }
  else if (ct === 'config_change') { kind = 'medium'; }
  const badge = el('span', { class: `pill ${kind}`, text: label });
  if (change.protected) {
    badge.title = 'Protected area — human-only, never automated';
    badge.className += ' protected';
  }
  return badge;
}

function renderRecommendation(rec) {
  if (!rec) return sectionBlock('Recommendation', el('p', { class: 'cell-muted', text: 'No recommendation available.' }));
  const change = (rec.proposed_changes || [])[0];
  const body = el('div', {},
    el('p', { class: 'rec-summary', text: rec.summary }),
    change ? el('div', { class: 'rec-change' },
      el('div', { class: 'subhead', text: 'Proposed fix' }),
      el('p', { class: 'rec-change-target', text: `${change.summary} Target: ${change.target || 'Unknown.'}` }),
      el('div', { class: 'change-meta' },
        el('span', { class: 'change-label', text: 'Type:' }),
        changeTypeBadge(change),
        change.protected ? el('span', { class: 'change-label protected-note', text: 'protected area — human only' }) : null,
        el('span', { class: 'change-label', text: change.diff ? 'has proposed patch' : 'no automated patch' })
      ),
      change.steps && change.steps.length ? bulletList(change.steps) : null,
      change.diff ? el('details', { class: 'diff-box' }, el('summary', { text: 'Proposed diff (review required; NOT applied)' }), el('pre', { class: 'diff-text', text: change.diff })) : null
    ) : null,
    sectionSubhead('Risks'),
    bulletList(rec.risks),
    sectionSubhead('Impact'),
    labelValueRows([
      ['Affected pipelines', (rec.impact.affected_pipelines || []).join(', ') || 'Unknown'],
      ['Affected models', (rec.impact.affected_models || []).join(', ') || 'Unknown'],
      ['Downstream users', (rec.impact.downstream_users || []).join(', ') || 'Unknown'],
      ['If nothing is done', rec.impact.impact_if_no_action || 'Unknown.'],
      ...(rec.impact.unknowns || []).map((u) => ['Unknown', u]),
    ]),
    sectionSubhead('Validation'),
    labelValueRows([
      ['Before approval', (rec.validation.before_apply || []).join(' ') || 'Unknown.'],
      ['After approval', (rec.validation.after_apply || []).join(' ') || 'Unknown.'],
      ['Success looks like', (rec.validation.success_criteria || []).join(' ') || 'Unknown.'],
      ...(rec.validation.unknowns || []).map((u) => ['Unknown', u]),
    ]),
    sectionSubhead('Rollback'),
    labelValueRows([
      ['How to undo', (rec.rollback.steps || []).join(' ') || 'Unknown.'],
      ['May not be reversible', (rec.rollback.irreversible_risks || []).join(' ') || 'Unknown.'],
      ...(rec.rollback.unknowns || []).map((u) => ['Unknown', u]),
    ])
  );
  return sectionBlock('Recommendation', body,
    el('span', { class: 'pill pending', text: rec.kind === 'FURTHER_INVESTIGATION' ? 'Further investigation' : 'Proposed fix' }));
}

function approvalLabel(status) {
  return status === 'AWAITING_HUMAN_APPROVAL' ? 'Awaiting human approval' : sentence(status || 'Awaiting human approval');
}

function renderApprovalPackage(id, ap) {
  if (!ap) return null;
  const exports = el('div', { class: 'export-actions' },
    el('a', { class: 'btn', href: '#', 'data-kind': 'md', 'data-id': id, text: 'Export markdown', onclick: exportApproval }),
    el('a', { class: 'btn', href: '#', 'data-kind': 'json', 'data-id': id, text: 'Export JSON', onclick: exportApproval })
  );
  return sectionBlock('Approval package',
    el('div', {},
      labelValueRows([
        ['Approval status', el('span', { class: 'pill pending', text: approvalLabel(ap.status) })],
        ['Action requested', ap.action_requested || 'Review and decide.'],
      ]),
      el('p', { class: 'approval-note', text: ap.export_note || 'No changes have been applied.' })
    ),
    exports
  );
}

async function exportApproval(e) {
  e.preventDefault();
  const btn = e.currentTarget;
  const kind = btn.getAttribute('data-kind');
  const id = btn.getAttribute('data-id');
  const token = getAuthToken();
  const headers = token ? { Authorization: `Bearer ${token}` } : {};
  try {
    const r = await fetch(`/incidents/${encodeURIComponent(id)}/approval-package.${kind}`, { headers });
    if (r.status === 401) { clearSessionAndLogin(); return; }
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `approval_${id}.${kind === 'md' ? 'md' : 'json'}`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  } catch (err) {
    alert('Export failed: ' + err.message);
  }
}

function renderDetail(id, data) {
  navOverview.classList.remove('active');
  const rep = data.report;
  const trace = data.trace || {};
  const audit = data.audit || { items: [] };
  const inc = data.incident || {};
  const top = rep ? (rep.hypotheses || []).find((h) => h.hypothesis_id === rep.top_hypothesis_id) : null;
  const diagnosed = diagnosedReal(rep, top);
  const title = titleFromAlert((rep && rep.title) || inc.title || id);
  if (crumb) {
    crumb.replaceChildren(el('a', {
      href: '/',
      text: 'All incidents',
      onclick: (e) => { e.preventDefault(); navigate('/'); },
    }));
  }
  const ap = data.approval_package || (rep && rep.approval_package);
  const fallback = Boolean((rep && rep.run_metadata && rep.run_metadata.llm_fallback)
    || (trace.llm_calls || []).some((c) => c.purpose === 'propose_hypotheses_fallback'));
  const fallbackReason = (rep && rep.run_metadata && rep.run_metadata.llm_fallback_reason) || null;
  const statusLabel = ap ? approvalLabel(ap.status) : rep
    ? (rep.verdict === 'FALSE_ALARM' ? 'False alarm' : rep.status === 'INCONCLUSIVE' ? 'Inconclusive' : sentence(rep.status || rep.verdict))
    : sentence(inc.state || 'pending');
  const statusClass = ap ? 'pending' : rep
    ? (rep.verdict === 'FALSE_ALARM' || rep.status === 'INCONCLUSIVE' ? 'inconclusive' : rep.status === 'FAILED' ? 'failed' : 'diagnosed')
    : 'neutral';

  app.replaceChildren(
    el('div', { class: 'page-head' },
      el('div', {}, el('h1', { text: title }), el('p', { class: 'sub', text: rep ? `Generated ${shortTime(rep.generated_at)}` : `Updated ${shortTime(inc.updated_at)}` })),
      el('span', { class: `pill ${statusClass}`, text: statusLabel })
    ),
    ...(fallback ? [el('div', { class: 'fallback-notice' },
      el('strong', { text: 'Rule-based fallback used (no live AI diagnosis)' }),
      el('span', { text: 'The live AI call failed and deterministic rules proposed the hypotheses. Confidence and recommendations are advisory only.' }),
      ...(fallbackReason ? [el('span', { text: `Reason: ${fallbackReason}` })] : [])
    )] : [])
  );

  if (!rep) {
    app.append(sectionBlock('Diagnosis', el('p', { class: 'cell-muted', text: 'No diagnosis available yet.' })));
    app.append(renderTechnicalDetails({}, trace, audit));
    return;
  }

  app.append(
    renderDiagnosis(rep, top, diagnosed),
    renderRecommendation(data.remediation || rep.remediation),
    renderApprovalPackage(id, ap),
    renderTechnicalDetails(rep, trace, audit)
  );
}

function navigate(path) {
  if (location.pathname !== path) history.pushState({}, '', path);
  route();
}

async function route() {
  if (!requireAuth()) {
    renderLogin();
    return;
  }
  app.replaceChildren(el('div', { class: 'loading' }, el('span', { class: 'spinner' }), ' Loading…'));
  const m = location.pathname.match(/^\/ui\/incidents\/([^/]+)\/?$/);
  try {
    if (m) {
      const id = decodeURIComponent(m[1]);
      const data = await api(`/incidents/${encodeURIComponent(id)}/overview`);
      renderDetail(id, data);
    } else {
      const data = await api('/api/overview');
      renderOverview(data);
    }
  } catch (err) {
    app.replaceChildren(el('div', { class: 'empty', text: `Failed to load data: ${err.message}` }));
  }
}

if (refreshBtn) refreshBtn.addEventListener('click', () => route());
window.addEventListener('popstate', route);
route();

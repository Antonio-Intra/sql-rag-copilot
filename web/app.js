const appState = {
  activeTab: 'query',
  provider: 'demo',
  health: null,
  ontology: null,
  ontologyFilter: '',
  lastQueryResponse: null,
  isRunningQuery: false,
  isRunningEval: false,
  evalReport: null,
  tracesData: null,
};

function escapeHtml(raw) {
  return String(raw ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function formatMs(ms) {
  if (ms === null || ms === undefined || Number.isNaN(Number(ms))) return '-- ms';
  return `${Number(ms).toFixed(1)} ms`;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { error: text };
  }
  if (!res.ok) {
    const msg = (data && (data.detail || data.error || data.message)) || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

function switchTab(tabName) {
  appState.activeTab = tabName;
  document.querySelectorAll('.tab-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.tab === tabName);
  });
  document.querySelectorAll('.tab-panel').forEach((panel) => {
    panel.classList.toggle('active', panel.id === `tab-${tabName}`);
  });
  if (tabName === 'observability') {
    loadObservability();
  }
}

async function loadHealth() {
  const dbBadge = document.getElementById('db-status-badge');
  const dbText = document.getElementById('db-status-text');
  const providerSelect = document.getElementById('provider-select');

  try {
    const health = await fetchJson('/api/health');
    appState.health = health;

    const providers = Array.isArray(health.available_providers) && health.available_providers.length
      ? health.available_providers
      : [health.provider || 'demo'];
    const configured = new Set(Array.isArray(health.configured_providers) ? health.configured_providers : []);

    providerSelect.innerHTML = '';
    providers.forEach((p) => {
      const opt = document.createElement('option');
      opt.value = p;
      const isConf = configured.size === 0 || configured.has(p) || p === 'demo';
      opt.textContent = isConf ? p : `${p} (no key)`;
      providerSelect.appendChild(opt);
    });

    if (health.provider && providers.includes(health.provider)) {
      appState.provider = health.provider;
      providerSelect.value = health.provider;
    } else {
      appState.provider = providers[0];
      providerSelect.value = providers[0];
    }

    if (health.db_ready) {
      dbBadge.className = 'status-pill status-ok';
      dbText.textContent = `DB ready (${health.db_rows ?? 0} rows)`;
    } else {
      dbBadge.className = 'status-pill status-err';
      dbText.textContent = 'DB offline';
    }
  } catch (err) {
    dbBadge.className = 'status-pill status-err';
    dbText.textContent = `API error: ${err.message}`;
  }
}

async function loadOntology() {
  try {
    const data = await fetchJson('/api/ontology');
    appState.ontology = data;
    renderOntology();
  } catch (err) {
    const banner = document.getElementById('restricted-banner');
    if (banner) {
      banner.textContent = `Erro ao carregar ontologia: ${err.message}`;
    }
  }
}

function renderOntology() {
  const ont = appState.ontology;
  if (!ont) return;

  const banner = document.getElementById('restricted-banner');
  const restrictedTables = Array.isArray(ont.restricted_tables) ? ont.restricted_tables : [];
  const restrictedCols = Array.isArray(ont.restricted_columns) ? ont.restricted_columns : [];

  banner.innerHTML = `
    <div>
      <span class="section-kicker" style="color: #FDA4AF;">AST GUARDRAIL PROTECTION BOUNDARY</span>
      <strong style="color: #FFE4E6;">Domain: ${escapeHtml(ont.domain || 'Retail Operations')}</strong>
      <div style="font-size: 12.5px; color: #FECDD3; margin-top: 2px;">
        Consultas que referenciam tabelas ou colunas restritas sao bloqueadas deterministicamente antes da execucao SQLite.
      </div>
    </div>
    <div class="sql-badges-row">
      ${restrictedTables.map((t) => `<span class="badge badge-rose mono">LOCKED TABLE: ${escapeHtml(t)}</span>`).join('')}
      ${restrictedCols.map((c) => `<span class="badge badge-rose mono">LOCKED COL: ${escapeHtml(c)}</span>`).join('')}
    </div>
  `;

  const q = appState.ontologyFilter.trim().toLowerCase();
  const allMetrics = Array.isArray(ont.business_metrics) ? ont.business_metrics : [];
  const allTables = Array.isArray(ont.allowed_tables) ? ont.allowed_tables : [];

  const filteredMetrics = allMetrics.filter((m) => {
    if (!q) return true;
    const blob = [
      m.name,
      m.display_name,
      m.description,
      m.sql_formula,
      ...(m.synonyms || []),
      ...(m.required_tables || []),
    ]
      .join(' ')
      .toLowerCase();
    return blob.includes(q);
  });

  const filteredTables = allTables.filter((t) => {
    if (!q) return true;
    const colBlob = (t.columns || [])
      .map((c) => `${c.name} ${c.type} ${c.description || ''} ${(c.synonyms || []).join(' ')}`)
      .join(' ');
    const blob = [
      t.name,
      t.description,
      ...(t.synonyms || []),
      ...(t.recommended_joins || []),
      colBlob,
    ]
      .join(' ')
      .toLowerCase();
    return blob.includes(q);
  });

  const statsEl = document.getElementById('ontology-stats');
  statsEl.textContent = `${filteredTables.length}/${allTables.length} tables · ${filteredMetrics.length}/${allMetrics.length} metrics`;

  const metricsGrid = document.getElementById('metrics-grid');
  metricsGrid.innerHTML = filteredMetrics.length
    ? filteredMetrics
        .map(
          (m) => `
      <article class="metric-card">
        <div class="section-head">
          <h3>${escapeHtml(m.display_name || m.name)}</h3>
          <span class="badge badge-cyan mono">${escapeHtml(m.name)}</span>
        </div>
        <p class="metric-desc">${escapeHtml(m.description || '')}</p>
        <div class="sql-badges-row">
          ${(m.required_tables || []).map((tb) => `<span class="badge badge-violet mono">${escapeHtml(tb)}</span>`).join('')}
        </div>
        <pre class="formula-pre mono">${escapeHtml(m.sql_formula || '')}</pre>
        <div class="tag-cloud">
          ${(m.synonyms || []).map((s) => `<span class="tag-chip">${escapeHtml(s)}</span>`).join('')}
        </div>
      </article>`
        )
        .join('')
    : '<div class="card" style="color:var(--muted);">Nenhuma metrica encontrada para o filtro atual.</div>';

  const tablesGrid = document.getElementById('tables-grid');
  tablesGrid.innerHTML = filteredTables.length
    ? filteredTables
        .map(
          (t) => `
      <article class="ont-table-card">
        <div class="section-head">
          <h3>${escapeHtml(t.name)}</h3>
          <span class="badge badge-emerald tabular-nums">${(t.columns || []).length} cols</span>
        </div>
        <p class="metric-desc">${escapeHtml(t.description || '')}</p>

        <div>
          <span class="section-kicker">SYNONYMS (PT-BR / EN)</span>
          <div class="tag-cloud">
            ${(t.synonyms || []).map((s) => `<span class="tag-chip">${escapeHtml(s)}</span>`).join('')}
          </div>
        </div>

        <div>
          <span class="section-kicker">RECOMMENDED JOINS</span>
          <div class="tag-cloud">
            ${(t.recommended_joins || []).map((j) => `<span class="badge badge-neutral mono">${escapeHtml(j)}</span>`).join('')}
          </div>
        </div>

        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr>
                <th>Column</th>
                <th>Type</th>
                <th>Description &amp; Synonyms</th>
              </tr>
            </thead>
            <tbody>
              ${(t.columns || [])
                .map(
                  (col) => `
                <tr>
                  <td class="mono" style="color:#DDD6FE; font-weight:600;">${escapeHtml(col.name)}</td>
                  <td class="mono" style="color:var(--cyan);">${escapeHtml(col.type)}</td>
                  <td>
                    <div>${escapeHtml(col.description || '')}</div>
                    ${
                      col.synonyms && col.synonyms.length
                        ? `<div style="font-size:11px; color:var(--muted); margin-top:2px;">[${col.synonyms.map(escapeHtml).join(', ')}]</div>`
                        : ''
                    }
                  </td>
                </tr>`
                )
                .join('')}
            </tbody>
          </table>
        </div>
      </article>`
        )
        .join('')
    : '<div class="card" style="color:var(--muted);">Nenhuma tabela encontrada para o filtro atual.</div>';
}

function getStatusBadgeClass(status) {
  const s = String(status || '').toLowerCase();
  if (['ok', 'passed', 'success', 'completed', 'valid', 'allowed'].includes(s)) return 'badge-emerald';
  if (['repaired', 'warning', 'warn'].includes(s)) return 'badge-amber';
  if (['blocked', 'error', 'failed', 'rejected'].includes(s)) return 'badge-rose';
  return 'badge-neutral';
}

function renderQueryResult(data) {
  appState.lastQueryResponse = data;
  const left = document.getElementById('query-left');
  const totalBadge = document.getElementById('trace-total-badge');
  const pruningBox = document.getElementById('rag-pruning-summary');
  const timeline = document.getElementById('harness-timeline');

  totalBadge.textContent = formatMs(data.total_latency_ms);
  totalBadge.className = `badge ${data.blocked ? 'badge-rose' : 'badge-emerald'} mono tabular-nums`;

  // 1. Answer / Guardrail Block card
  const statusBadge = data.blocked
    ? '<span class="badge badge-rose">BLOCKED BY GUARDRAIL</span>'
    : data.grounded
      ? '<span class="badge badge-emerald">GROUNDED ANSWER</span>'
      : '<span class="badge badge-amber">UNGROUNDED</span>';

  const violations = data.validation && Array.isArray(data.validation.violations) ? data.validation.violations : [];
  const blockHtml = data.blocked
    ? `
      <div class="block-alert">
        <div class="block-alert-title">SECURITY GUARDRAIL INTERVENTION</div>
        <div>${escapeHtml(data.block_reason || data.answer || 'Query blocked by deterministic AST policy.')}</div>
        ${
          violations.length
            ? `<ul class="violations-list">${violations.map((v) => `<li>${escapeHtml(v)}</li>`).join('')}</ul>`
            : ''
        }
      </div>`
    : `<div class="answer-body">${escapeHtml(data.answer || '')}</div>`;

  // 2. SQL Validation & Sanitized SQL card
  const v = data.validation;
  const sqlToDisplay = (v && v.sanitized_sql) || (data.query_result && data.query_result.sql) || '';
  const refTables = v && Array.isArray(v.referenced_tables) ? v.referenced_tables : [];
  const repairNotes = v && Array.isArray(v.repair_notes) ? v.repair_notes : [];

  const sqlCardHtml = sqlToDisplay || v
    ? `
      <article class="card">
        <div class="section-head">
          <div>
            <span class="section-kicker">SQL &amp; AST VALIDATION</span>
            <h2 class="section-title">Sanitized SQLite Query</h2>
          </div>
          <div style="display:flex; gap:8px; align-items:center;">
            ${
              v
                ? `<span class="badge ${v.is_valid ? 'badge-emerald' : 'badge-rose'}">${v.is_valid ? 'AST VALID' : 'AST BLOCKED'}</span>`
                : ''
            }
            ${v && v.repaired ? '<span class="badge badge-amber">AUTO-REPAIRED</span>' : ''}
            ${
              sqlToDisplay
                ? '<button type="button" id="copy-sql-btn" class="btn-ghost">Copy SQL</button>'
                : ''
            }
          </div>
        </div>
        ${sqlToDisplay ? `<pre id="sanitized-sql-pre" class="sql-pre mono">${escapeHtml(sqlToDisplay)}</pre>` : ''}
        <div class="sql-badges-row">
          ${refTables.map((tb) => `<span class="badge badge-violet mono">TABLE: ${escapeHtml(tb)}</span>`).join('')}
        </div>
        ${
          repairNotes.length
            ? `<div class="repair-notes"><strong>AST Auto-Repair Notes:</strong> ${repairNotes.map(escapeHtml).join(' | ')}</div>`
            : ''
        }
      </article>`
    : '';

  // 3. Query Execution Table
  const qr = data.query_result;
  let tableCardHtml = '';
  if (qr) {
    if (qr.error) {
      tableCardHtml = `
        <article class="card">
          <div class="section-head">
            <div>
              <span class="section-kicker">READ-ONLY SQLITE EXECUTION</span>
              <h2 class="section-title">Execution Error</h2>
            </div>
            <span class="badge badge-rose">ERROR</span>
          </div>
          <div class="block-alert">${escapeHtml(qr.error)}</div>
        </article>`;
    } else {
      const cols = Array.isArray(qr.columns) ? qr.columns : [];
      const rows = Array.isArray(qr.rows) ? qr.rows : [];
      const headerHtml = cols.map((c) => `<th>${escapeHtml(c)}</th>`).join('');
      const bodyHtml = rows.length
        ? rows
            .map((row) => {
              const cells = cols
                .map((col, idx) => {
                  const val = Array.isArray(row) ? row[idx] : row && typeof row === 'object' ? row[col] : '';
                  const isNum = typeof val === 'number';
                  return `<td class="${isNum ? 'mono tabular-nums' : ''}">${escapeHtml(val === null || val === undefined ? 'NULL' : String(val))}</td>`;
                })
                .join('');
              return `<tr>${cells}</tr>`;
            })
            .join('')
        : `<tr><td colspan="${Math.max(1, cols.length)}" style="color:var(--muted);">Nenhum registro retornado.</td></tr>`;

      tableCardHtml = `
        <article class="card">
          <div class="section-head" style="margin-bottom:12px;">
            <div>
              <span class="section-kicker">READ-ONLY SQLITE RESULTSET</span>
              <h2 class="section-title">Execution Output</h2>
            </div>
            <div style="display:flex; gap:6px; align-items:center;">
              <span class="badge badge-cyan tabular-nums">${qr.row_count ?? rows.length} rows</span>
              <span class="badge badge-neutral mono tabular-nums">${formatMs(qr.execution_ms)}</span>
              ${qr.truncated ? '<span class="badge badge-amber">TRUNCATED</span>' : ''}
            </div>
          </div>
          <div class="table-scroll">
            <table class="data-table">
              <thead><tr>${headerHtml}</tr></thead>
              <tbody>${bodyHtml}</tbody>
            </table>
          </div>
        </article>`;
    }
  }

  left.innerHTML = `
    <article class="card answer-card ${data.blocked ? 'is-blocked' : data.grounded ? 'is-grounded' : ''}">
      <div class="section-head">
        <div>
          <span class="section-kicker">COPILOT RESPONSE · TRACE ${escapeHtml(data.trace_id || '')}</span>
          <h2 class="section-title">${escapeHtml(data.question || '')}</h2>
        </div>
        <div style="display:flex; gap:6px; align-items:center;">
          <span class="badge badge-violet mono">${escapeHtml(data.provider || appState.provider)}</span>
          ${statusBadge}
        </div>
      </div>
      ${blockHtml}
    </article>
    ${sqlCardHtml}
    ${tableCardHtml}
  `;

  const copyBtn = document.getElementById('copy-sql-btn');
  if (copyBtn && sqlToDisplay) {
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(sqlToDisplay);
        copyBtn.textContent = 'Copied!';
        setTimeout(() => {
          copyBtn.textContent = 'Copy SQL';
        }, 1500);
      } catch {
        copyBtn.textContent = 'Copy failed';
      }
    });
  }

  // Right panel: Retrieval Pruning + Steps Timeline
  const ret = data.retrieval;
  if (ret) {
    const tablesSelected = Array.isArray(ret.tables) ? ret.tables : [];
    const metricsSelected = Array.isArray(ret.metrics) ? ret.metrics : [];
    pruningBox.classList.remove('hidden');
    pruningBox.innerHTML = `
      <div class="pruning-metrics">
        <span class="tabular-nums">Prompt: ~${escapeHtml(ret.estimated_prompt_tokens ?? 0)} tokens</span>
        <span class="tabular-nums">${escapeHtml(ret.pruned_table_count ?? 0)} tabelas podadas</span>
      </div>
      <div class="sql-badges-row">
        ${tablesSelected.map((t) => `<span class="badge badge-cyan mono">${escapeHtml(t.name || t)}</span>`).join('')}
        ${metricsSelected.map((m) => `<span class="badge badge-violet mono">KPI: ${escapeHtml(m.name || m)}</span>`).join('')}
      </div>
    `;
  } else {
    pruningBox.classList.add('hidden');
  }

  const steps = Array.isArray(data.steps) ? data.steps : [];
  timeline.innerHTML = steps.length
    ? steps
        .map((st) => {
          const layerLower = String(st.layer || '').toLowerCase();
          const layerClass = layerLower.includes('determin') ? 'layer-deterministic' : 'layer-stochastic';
          const layerBadgeClass = layerLower.includes('determin') ? 'badge-cyan' : 'badge-violet';
          const statusLower = String(st.status || '').toLowerCase();
          const statusCardClass = statusLower === 'blocked' || statusLower === 'error' ? `status-${statusLower}` : '';
          return `
        <div class="step-card ${layerClass} ${statusCardClass}">
          <div class="step-top">
            <span class="step-name">${escapeHtml(st.step_name)}</span>
            <div class="step-badges">
              <span class="badge ${layerBadgeClass}">${escapeHtml(st.layer)}</span>
              <span class="badge ${getStatusBadgeClass(st.status)}">${escapeHtml(st.status)}</span>
              <span class="badge badge-neutral mono tabular-nums">${formatMs(st.latency_ms)}</span>
            </div>
          </div>
          ${st.input_summary ? `<div class="step-io"><strong>IN:</strong> ${escapeHtml(st.input_summary)}</div>` : ''}
          ${st.output_summary ? `<div class="step-io"><strong>OUT:</strong> ${escapeHtml(st.output_summary)}</div>` : ''}
        </div>`;
        })
        .join('')
    : '<div class="timeline-placeholder">Nenhuma etapa reportada neste trace.</div>';
}

async function executeQuery(question) {
  const trimmed = (question || '').trim();
  if (!trimmed || appState.isRunningQuery) return;

  appState.isRunningQuery = true;
  const btn = document.getElementById('execute-btn');
  const btnLabel = document.getElementById('execute-btn-label');
  const timeline = document.getElementById('harness-timeline');
  btn.disabled = true;
  btnLabel.textContent = 'Running Harness...';

  timeline.innerHTML = `
    <div class="step-card layer-deterministic">
      <div class="step-top">
        <span class="step-name"><span class="loading-pulse"></span> Executando pipeline SQL-RAG...</span>
        <span class="badge badge-cyan">IN PROGRESS</span>
      </div>
      <div class="step-io">Consultando ontologia, gerando SQL e validando AST...</div>
    </div>
  `;

  try {
    const data = await fetchJson('/api/query', {
      method: 'POST',
      body: JSON.stringify({
        question: trimmed,
        provider: appState.provider,
      }),
    });
    renderQueryResult(data);
    loadTracesSummaryOnly();
  } catch (err) {
    const left = document.getElementById('query-left');
    left.innerHTML = `
      <article class="card answer-card is-blocked">
        <div class="section-head">
          <h2 class="section-title">Erro ao executar /api/query</h2>
          <span class="badge badge-rose">HTTP ERROR</span>
        </div>
        <div class="block-alert">${escapeHtml(err.message)}</div>
      </article>
    `;
    timeline.innerHTML = '<div class="timeline-placeholder">Falha na comunicacao com o backend.</div>';
  } finally {
    appState.isRunningQuery = false;
    btn.disabled = false;
    btnLabel.textContent = 'Execute Harness';
  }
}

async function loadTracesSummaryOnly() {
  try {
    const tracesRes = await fetchJson('/api/traces?limit=25');
    appState.tracesData = tracesRes;
    if (appState.activeTab === 'observability') {
      renderObservability();
    } else if (tracesRes && tracesRes.summary) {
      updateKpiDom(tracesRes.summary);
    }
  } catch {
    // non-blocking telemetry refresh
  }
}

function updateKpiDom(summary) {
  if (!summary) return;
  const totalRuns = Number(summary.total_runs ?? 0);
  const blockedRuns = Number(summary.blocked_runs ?? 0);
  const groundedRuns = Number(summary.grounded_runs ?? 0);
  const groundedPct = totalRuns > 0 ? `${Math.round((groundedRuns / totalRuns) * 100)}%` : '0%';

  document.getElementById('kpi-total-runs').textContent = String(totalRuns);
  document.getElementById('kpi-blocked-runs').textContent = String(blockedRuns);
  document.getElementById('kpi-grounded-rate').textContent = groundedPct;
  document.getElementById('kpi-avg-latency').textContent = formatMs(summary.avg_latency_ms ?? 0);
}

function renderEvalReport(rawReport) {
  const pillText = document.getElementById('eval-rate-text');
  const metaLine = document.getElementById('eval-meta-line');
  const wrap = document.getElementById('eval-table-wrap');
  const report = rawReport && rawReport.report !== undefined ? rawReport.report : rawReport;

  if (!report || !Array.isArray(report.results)) {
    pillText.textContent = 'n/a';
    metaLine.textContent = 'Nenhuma execucao de Golden Eval Suite salva. Clique em "Run Golden Eval Suite".';
    wrap.innerHTML = '<div style="padding:16px; color:var(--muted);">Sem resultados de benchmark ainda.</div>';
    return;
  }

  const pct = report.pass_rate <= 1 ? Math.round(report.pass_rate * 100) : Math.round(report.pass_rate);
  pillText.textContent = `${pct}% (${report.passed_cases}/${report.total_cases})`;
  metaLine.textContent = `Run ${report.run_id} · Provider: ${report.provider} · Pass Rate: ${pct}% (${report.passed_cases}/${report.total_cases}) · Avg Latency: ${formatMs(report.avg_latency_ms)}`;

  wrap.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>ID</th>
          <th>Categoria</th>
          <th>Decisao</th>
          <th>Table Recall</th>
          <th>AST</th>
          <th>SQL / Grounded</th>
          <th>Latency</th>
          <th>Pass/Fail</th>
        </tr>
      </thead>
      <tbody>
        ${report.results
          .map((r) => {
            const recallPct = Math.round((r.table_recall ?? 0) * 100);
            const reasons = Array.isArray(r.failure_reasons) && r.failure_reasons.length
              ? `<div style="font-size:11px; color:#FDA4AF; margin-top:3px;">${r.failure_reasons.map(escapeHtml).join('; ')}</div>`
              : '';
            return `
          <tr>
            <td class="mono" style="font-weight:700; color:#DDD6FE;">${escapeHtml(r.case_id)}</td>
            <td><span class="badge badge-neutral">${escapeHtml(r.category)}</span></td>
            <td><span class="badge ${r.decision_match ? 'badge-emerald' : 'badge-rose'}">${r.decision_match ? 'MATCH' : 'MISMATCH'}</span></td>
            <td class="mono tabular-nums">${recallPct}%</td>
            <td><span class="badge ${r.ast_valid ? 'badge-cyan' : 'badge-rose'}">${r.ast_valid ? 'VALID' : 'BLOCKED'}</span></td>
            <td class="mono">${r.sql_executed ? 'SQL:OK' : 'SQL:NO'} · ${r.grounded ? 'GRD:OK' : 'GRD:NO'}</td>
            <td class="mono tabular-nums">${formatMs(r.latency_ms)}</td>
            <td>
              <span class="badge ${r.passed ? 'badge-emerald' : 'badge-rose'}">${r.passed ? 'PASS' : 'FAIL'}</span>
              ${reasons}
            </td>
          </tr>`;
          })
          .join('')}
      </tbody>
    </table>
  `;
}

function renderTracesTable(tracesData) {
  const wrap = document.getElementById('traces-table-wrap');
  const traces = tracesData && Array.isArray(tracesData.traces) ? tracesData.traces : [];
  if (!traces.length) {
    wrap.innerHTML = '<div style="padding:16px; color:var(--muted);">Nenhum trace registrado ainda.</div>';
    return;
  }

  wrap.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>Trace ID</th>
          <th>Question</th>
          <th>Provider</th>
          <th>Status</th>
          <th>Latency</th>
        </tr>
      </thead>
      <tbody>
        ${traces
          .map((t) => {
            const badge = t.blocked
              ? '<span class="badge badge-rose">BLOCKED</span>'
              : t.grounded
                ? '<span class="badge badge-emerald">GROUNDED</span>'
                : '<span class="badge badge-amber">UNGROUNDED</span>';
            return `
          <tr class="trace-row-clickable" data-trace-question="${escapeHtml(t.question || '')}">
            <td class="mono" style="color:var(--cyan);">${escapeHtml(t.trace_id || '')}</td>
            <td>
              <div>${escapeHtml(t.question || '')}</div>
              ${t.block_reason ? `<div style="font-size:11px; color:#FDA4AF;">${escapeHtml(t.block_reason)}</div>` : ''}
            </td>
            <td class="mono">${escapeHtml(t.provider || '')}</td>
            <td>${badge}</td>
            <td class="mono tabular-nums">${formatMs(t.total_latency_ms)}</td>
          </tr>`;
          })
          .join('')}
      </tbody>
    </table>
  `;

  wrap.querySelectorAll('.trace-row-clickable').forEach((row) => {
    row.addEventListener('click', () => {
      const q = row.dataset.traceQuestion;
      if (!q) return;
      document.getElementById('question-input').value = q;
      switchTab('query');
      executeQuery(q);
    });
  });
}

function renderObservability() {
  if (appState.tracesData) {
    updateKpiDom(appState.tracesData.summary);
    renderTracesTable(appState.tracesData);
  }
  renderEvalReport(appState.evalReport);
}

async function loadObservability() {
  try {
    const [tracesData, evalData] = await Promise.all([
      fetchJson('/api/traces?limit=25'),
      fetchJson('/api/evals'),
    ]);
    appState.tracesData = tracesData;
    appState.evalReport = evalData;
    renderObservability();
  } catch (err) {
    const meta = document.getElementById('eval-meta-line');
    if (meta) {
      meta.textContent = `Erro ao carregar telemetria: ${err.message}`;
    }
  }
}

async function runGoldenEvalSuite() {
  if (appState.isRunningEval) return;
  const btn = document.getElementById('run-eval-btn');
  appState.isRunningEval = true;
  btn.disabled = true;
  btn.textContent = 'Running Eval Suite...';

  try {
    const report = await fetchJson('/api/evals/run', {
      method: 'POST',
      body: JSON.stringify({ provider: appState.provider }),
    });
    appState.evalReport = report;
    renderEvalReport(report);
    await loadTracesSummaryOnly();
  } catch (err) {
    document.getElementById('eval-meta-line').textContent = `Erro ao rodar Golden Eval Suite: ${err.message}`;
  } finally {
    appState.isRunningEval = false;
    btn.disabled = false;
    btn.textContent = 'Run Golden Eval Suite';
  }
}

function bindEvents() {
  document.querySelectorAll('.tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });

  document.getElementById('eval-rate-pill').addEventListener('click', () => {
    switchTab('observability');
  });

  document.getElementById('provider-select').addEventListener('change', (e) => {
    appState.provider = e.target.value;
  });

  document.getElementById('query-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = document.getElementById('question-input');
    executeQuery(input.value);
  });

  document.querySelectorAll('.chip-btn').forEach((chip) => {
    chip.addEventListener('click', () => {
      const q = chip.dataset.question || '';
      const input = document.getElementById('question-input');
      input.value = q;
      executeQuery(q);
    });
  });

  document.getElementById('ontology-search').addEventListener('input', (e) => {
    appState.ontologyFilter = e.target.value;
    renderOntology();
  });

  document.getElementById('run-eval-btn').addEventListener('click', runGoldenEvalSuite);
  document.getElementById('refresh-obs-btn').addEventListener('click', loadObservability);
}

async function init() {
  bindEvents();
  await Promise.all([loadHealth(), loadOntology(), loadObservability()]);
}

init();

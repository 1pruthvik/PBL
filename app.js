const $ = (s) => document.querySelector(s);
const result = $('#sim-result');
const budget = $('#budget');
let state = { events: [], policy: {} };
let maxModelBytes = 5_000_000;
let parityPayload = null;

function esc(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function showToast(msg) {
  const toast = $('#toast');
  if (!toast) return;
  toast.textContent = msg;
  toast.classList.add('show');
  setTimeout(() => toast.classList.remove('show'), 2200);
}

async function api(path, body, rawBytes = null, extraHeaders = {}, operator = false) {
  const headers = { ...extraHeaders };
  if (rawBytes === null && body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  const key = sessionStorage.getItem(operator ? 'modelguard_operator_key' : 'modelguard_api_key');
  if (key) headers.Authorization = `Bearer ${key}`;
  const r = await fetch(path, {
    method: rawBytes !== null || body !== undefined ? 'POST' : 'GET',
    headers,
    body: rawBytes !== null ? rawBytes : body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await r.json();
  if (!r.ok) {
    const err = Error(data.error || `Request failed (${r.status})`);
    err.status = r.status;
    err.payload = data;
    throw err;
  }
  return data;
}

budget.addEventListener('input', () => {
  $('#budget-value').textContent = Number(budget.value).toLocaleString();
});

function render(s) {
  state = s;
  $('#api-status').textContent = s.api === 'local-only' ? 'Local model · ready' : 'Connected';
  $('#model-name').textContent = s.model;
  $('#train-count').textContent = `${s.trained_on.toLocaleString()} generated training rows`;
  $('#teacher-accuracy').innerHTML = `${s.teacher_accuracy}<small>%</small>`;
  if (s.calibration) {
    $('#benign-fpr').innerHTML = `${s.calibration.heldout_benign_fpr}<small>%</small>`;
    $('#calibration-info').textContent = `${s.calibration.heldout_benign_sessions} benign sessions · thr ${s.calibration.calibrated_threshold}`;
  }
  $('#query-count').textContent = (s.queries || 0).toLocaleString();
  $('#session-state').textContent = s.queries ? 'Active session' : 'Awaiting run';
  $('#fidelity').innerHTML = s.fidelity === null ? '—<small>%</small>' : `${s.fidelity}<small>%</small>`;
  $('#fidelity-run').textContent = s.run_id ? `Run ${s.run_id}` : 'No run yet';
  $('#latest-run').textContent = s.run_id ? `RUN ${s.run_id}` : 'NO RUN ID';
  $('#risk-state').textContent = s.flags ? `${s.flags} monitor alert${s.flags === 1 ? '' : 's'}` : 'No alerts';
  $('#risk-state').style.color = s.flags ? '#8a4d2d' : '#596a2d';
  if (s.policy) {
    $('#rate-limit').checked = s.policy.rate_limit;
    $('#pattern-detect').checked = s.policy.pattern_detect;
    $('#confidence').checked = !s.policy.confidence;
    if ($('#block-flagged')) $('#block-flagged').checked = Boolean(s.policy.block_flagged);
  }
  if (s.events?.length) {
    $('#activity').innerHTML = s.events
      .map(
        (e) =>
          `<tr><td class="event-name">${esc(e.event)}<small>Run ID ${esc(e.run_id)}</small></td><td>${Number(e.volume).toLocaleString()}</td><td><b>${esc(e.fidelity)}%</b></td><td>${esc(e.substitute_accuracy ?? '—')}%</td><td><span class="status-pill ${e.flagged ? 'flagged' : ''}">${esc(e.detection)}</span></td><td>${esc(e.status)}</td></tr>`
      )
      .join('');
  } else {
    $('#activity').innerHTML =
      '<tr class="empty-row"><td colspan="6">No local experiment records. Run a query strategy to populate this trace.</td></tr>';
  }
}

function showStudyError(message) {
  result.className = 'experiment-result alert';
  result.innerHTML = `<span class="result-mark">⚠</span><span>${esc(message)}</span>`;
}

async function refresh() {
  try {
    render(await api('/api/state'));
  } catch (e) {
    if (e.status === 401) {
      $('#api-status').textContent = 'API key required';
      showStudyError('A user API key is required to view the research workspace. Enter the API key under For developers; this is separate from the operator key used to change safety policies.');
    } else {
      $('#api-status').textContent = 'Model offline';
      showStudyError(`Unable to reach the local model API: ${e.message}. Run python server.py to start the authorized lab.`);
    }
  }
}

const menuBtn = $('#menu');
menuBtn.addEventListener('click', () => {
  const open = $('#sidebar').classList.toggle('open');
  menuBtn.setAttribute('aria-expanded', String(open));
});
document.querySelectorAll('.nav-item').forEach((a) =>
  a.addEventListener('click', () => {
    $('#sidebar').classList.remove('open');
    menuBtn.setAttribute('aria-expanded', 'false');
  })
);

function setPolicyReadOnly(readOnly, message = '') {
  for (const id of ['rate-limit', 'pattern-detect', 'block-flagged', 'confidence']) {
    const control = $('#' + id);
    if (control) control.disabled = readOnly;
  }
  const foot = $('.policy-foot');
  if (foot) foot.setAttribute('title', message);
  const access = $('#policy-access-note');
  if (access) access.textContent = message;
}

setPolicyReadOnly(!sessionStorage.getItem('modelguard_operator_key'), sessionStorage.getItem('modelguard_operator_key') ? '' : 'Read only: set operator credentials to change policy.');

for (const [id, key] of [
  ['rate-limit', 'rate_limit'],
  ['pattern-detect', 'pattern_detect'],
  ['block-flagged', 'block_flagged'],
  ['confidence', 'confidence'],
]) {
  const el = $('#' + id);
  if (!el) continue;
  el.addEventListener('change', async (e) => {
    try {
      const value = key === 'confidence' ? !e.target.checked : e.target.checked;
      const p = await api('/api/policy', { [key]: value }, null, {}, true);
      state.policy = p.policy;
      showToast(
        key === 'confidence'
          ? `Confidence scores ${e.target.checked ? 'hidden' : 'visible'}`
          : `${key.replaceAll('_', ' ')} ${e.target.checked ? 'enabled' : 'disabled'}`
      );
      await refreshDeployedModel();
    } catch (err) {
      e.target.checked = !e.target.checked;
      if (err.status === 401 || err.status === 403) {
        setPolicyReadOnly(true, 'Operator authorization required. Safety settings are shown for transparency but cannot be changed with a user API key.');
      } else showStudyError(err.message);
    }
  });
}

$('#run').addEventListener('click', async () => {
  const btn = $('#run');
  btn.disabled = true;
  btn.innerHTML = '<span>◌</span> Training substitute…';
  result.className = 'experiment-result';
  result.innerHTML =
    '<span class="result-mark">✳</span><span>Querying the isolated synthetic teacher, running the benign-calibrated monitor, and fitting a substitute from returned labels…</span>';
  try {
    const out = await api('/api/run', {
      strategy: $('#strategy').value,
      budget: Number(budget.value),
      substitute: 'logistic regression',
    });
    render(await api('/api/state'));
    result.className = 'experiment-result ' + (out.flagged ? 'alert' : 'success');
    const delayNote = out.detection_delay ? `detected at q=${out.detection_delay}` : 'below calibrated threshold';
    result.innerHTML = `<span class="result-mark">${out.flagged ? '⚑' : '✓'}</span><span><b>${out.fidelity}% teacher agreement</b> · Teacher accuracy ${out.teacher_accuracy}% · Substitute accuracy ${out.substitute_accuracy}% · Monitor ${delayNote} (score ${out.monitor_score} vs thr ${out.calibrated_threshold}, benign FPR ${out.benign_fpr_calibrated}%) · ${out.mean_latency_ms} ms/query. Run ID <code>${esc(out.run_id)}</code>. ${esc(out.disclaimer)}</span>`;
  } catch (e) {
    showStudyError(e.message);
  } finally {
    btn.disabled = false;
    btn.innerHTML = '<span>↗</span> RUN AGAINST STUDY TEACHER';
  }
});

$('#reset').addEventListener('click', async () => {
  try {
    await api('/api/reset', {});
    render(await api('/api/state'));
    result.className = 'experiment-result';
    result.innerHTML = '<span class="result-mark">✳</span><span>Session reset. Run a new local experiment when ready.</span>';
    showToast('Session reset');
  } catch (e) {
    showStudyError(e.message);
  }
});

// Keyboard activation on custom file-drop labels
for (const labelSelector of ['#drop-zone-label', '.parity-file-label']) {
  const el = $(labelSelector);
  if (!el) continue;
  el.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      const targetId = el.getAttribute('for');
      if (targetId) $('#' + targetId)?.click();
    }
  });
}

// Safe model handoff: JSON linear.v1, JSON onnx.v1, or raw .onnx
let selectedModelFile = null;
const modelStatus = $('#model-status');
const modelFile = $('#model-file');
const uploadBtn = $('#upload-model');
const onnxMetaBox = $('#onnx-meta-fields');
const UNSUPPORTED_EXTS = ['.pkl', '.pickle', '.joblib', '.cloudpickle', '.pt', '.pth', '.skops', '.safetensors'];

function setModelStatus(message, type = '') {
  modelStatus.textContent = message;
  modelStatus.className = `model-status ${type}`;
}

async function refreshAudit() {
  const tbody = $('#audit-rows');
  try {
    const data = await api('/api/audit');
    if (!data.events?.length) {
      tbody.innerHTML = '<tr class="empty-row"><td colspan="6">No protected API events recorded yet in this session.</td></tr>';
      return;
    }
    tbody.innerHTML = data.events
      .map(
        (ev) =>
          `<tr><td>${esc(ev.timestamp)}</td><td class="mono">${esc(ev.request_id)}</td><td class="mono">${esc(ev.model_id)}</td><td><span class="status-pill ${ev.status_code >= 400 ? 'flagged' : ''}">${esc(ev.policy_action)}</span></td><td>${esc(ev.status_code)}</td><td>${ev.latency_ms != null ? `${esc(ev.latency_ms)} ms` : '—'}</td></tr>`
      )
      .join('');
  } catch (e) {
    if (e.status === 401) {
      tbody.innerHTML = '<tr class="empty-row"><td colspan="6">Bearer key required: paste your configured key above to inspect audit telemetry.</td></tr>';
    } else {
      tbody.innerHTML = `<tr class="empty-row"><td colspan="6">Audit telemetry unavailable: ${esc(e.message)}</td></tr>`;
    }
  }
}

async function refreshDeployedModel() {
  try {
    const [info, gateway] = await Promise.all([api('/api/model'), api('/api/gateway/status')]);
    const m = info.model;
    maxModelBytes = info.max_model_bytes || 5_000_000;
    $('#upload-limits-hint').textContent = `linear.v1 / onnx.v1 / .onnx · up to ${(maxModelBytes / 1_000_000).toFixed(1)} MB · ONNX Runtime ${info.onnx_available ? 'ready' : 'unavailable'}`;
    $('#deployed-model-name').textContent = m.name;
    $('#deployed-model-format').textContent = m.format;
    $('#deployed-model-task').textContent = m.task.replaceAll('_', ' ');
    $('#deployed-model-id').textContent = m.model_id;
    const schemaFields = m.output_schema?.fields?.join(', ') || 'prediction';
    $('#deployed-output-schema').textContent = `${m.output_name} (${schemaFields})`;
    const authLabel = info.protection.auth_required ? 'Bearer auth ON' : 'Auth optional (off)';
    const rateLabel = info.protection.rate_limit_enabled ? `${info.protection.requests_per_minute} req/min` : 'Rate cap off';
    const st = info.protection.stats || {};
    const statsLabel = `${st.requests || 0} req · ${st.blocked || 0} blocked · ${st.alerts || 0} alerts`;
    const outputPolicy = gateway.output_defense_enabled
      ? `${gateway.output_defense} (ε=${gateway.quantization_epsilon_l1}, ${gateway.calibration_seed_vectors || 0} seed vectors)`
      : gateway.output_defense || 'pass-through only';
    $('#deployed-policy').textContent = `Gateway: ${gateway.upstream_mode} · ${outputPolicy} · ${rateLabel} · ${authLabel} (${statsLabel})`;
    $('#deployed-persistence').textContent = info.persistence?.persisted
      ? 'Saved in local instance/'
      : 'In-memory demo teacher';
    $('#instance-state').innerHTML = '<i></i> PROTECTED';
    $('#instance-state').classList.toggle('uploaded', info.is_uploaded);
    $('#restore-model').hidden = !info.is_uploaded;

    const chips = $('#deployed-feature-order');
    chips.replaceChildren();
    m.feature_names.forEach((fname, idx) => {
      const chip = document.createElement('span');
      chip.className = 'feature-chip';
      chip.textContent = `${idx + 1}. ${fname}`;
      chips.append(chip);
    });

    const fields = $('#prediction-fields');
    fields.replaceChildren();
    m.feature_names.forEach((name, i) => {
      const wrap = document.createElement('label');
      wrap.className = 'prediction-field';
      wrap.setAttribute('for', `feature-${i}`);
      const caption = document.createElement('span');
      caption.textContent = `${i + 1}. ${name}`;
      const input = document.createElement('input');
      input.type = 'number';
      input.step = 'any';
      input.id = `feature-${i}`;
      input.value = (m.input_defaults?.[i] ?? 0).toString();
      input.setAttribute('aria-label', `${name} (feature ${i + 1})`);
      wrap.append(caption, input);
      fields.append(wrap);
    });
    fields.dataset.count = m.feature_names.length;
    fields.dataset.names = JSON.stringify(m.feature_names);

    const exampleVec = JSON.stringify(m.input_defaults || m.feature_names.map(() => 0));
    const authFlag = info.protection.auth_required ? ' -H "Authorization: Bearer $MODELGUARD_API_KEY"' : '';
    $('#api-example-cmd').textContent = `curl -X POST /gateway/predict${authFlag} -H "Content-Type: application/json" -d '{"features":${exampleVec}}'`;
    const pyHeader = info.protection.auth_required
      ? ', headers={"Authorization": f"Bearer {os.environ[\'MODELGUARD_API_KEY\']}"}'
      : '';
    if ($('#api-python-cmd')) {
      $('#api-python-cmd').textContent = `import os, requests\nresp = requests.post("http://127.0.0.1:8000/gateway/predict", json={"features": ${exampleVec}}${pyHeader})\nprint(resp.json())  # use resp.json()["prediction"]`;
    }
    $('#auth-status-hint').innerHTML = info.protection.auth_required
      ? 'Server enforces <code>MODELGUARD_API_KEY</code> bearer auth. Key is stored in this browser tab only.'
      : 'Optional: start server with <code>MODELGUARD_API_KEY</code> to require bearer auth.';

    if (info.persistence?.startup_warning) {
      setModelStatus(info.persistence.startup_warning, 'error');
    } else {
      setModelStatus(
        info.is_uploaded
          ? `Protected model loaded (${m.format}) · fingerprint ${m.model_id}. Gateway output policy: ${gateway.output_defense || 'pass-through only'}.`
          : `Demo teacher is active. Gateway upstream: ${gateway.upstream_mode}. Upload a supported model to wrap your model in the protected API.`,
        info.is_uploaded ? 'ok' : ''
      );
    }
    await refreshAudit();
  } catch (e) {
    $('#instance-state').textContent = 'OFFLINE';
    setModelStatus(`Model API unavailable: ${e.message}`, 'error');
  }
}

modelFile.addEventListener('change', () => {
  selectedModelFile = modelFile.files?.[0] || null;
  if (!selectedModelFile) {
    uploadBtn.disabled = true;
    onnxMetaBox.hidden = true;
    return;
  }
  const lower = selectedModelFile.name.toLowerCase();
  if (UNSUPPORTED_EXTS.some((ext) => lower.endsWith(ext))) {
    selectedModelFile = null;
    modelFile.value = '';
    uploadBtn.disabled = true;
    onnxMetaBox.hidden = true;
    setModelStatus(
      'Rejected: pickle, joblib, PyTorch (.pt/.pth), skops, and standalone safetensors artifacts are unsupported. Export to ONNX (.onnx) or modelguard.linear.v1 JSON.',
      'error'
    );
    return;
  }
  const isOnnx = lower.endsWith('.onnx');
  onnxMetaBox.hidden = !isOnnx;
  if (isOnnx && !$('#onnx-name').value.trim()) {
    $('#onnx-name').value = selectedModelFile.name.replace(/\.onnx$/i, '');
  }
  uploadBtn.disabled = false;
  setModelStatus(`${selectedModelFile.name} selected · ${Math.max(1, Math.ceil(selectedModelFile.size / 1024))} KB. Ready to validate and protect.`);
});

uploadBtn.addEventListener('click', async () => {
  if (!selectedModelFile) return;
  if (selectedModelFile.size > maxModelBytes) {
    setModelStatus(`Model artifact must be smaller than ${(maxModelBytes / 1_000_000).toFixed(1)} MB.`, 'error');
    return;
  }
  uploadBtn.disabled = true;
  uploadBtn.textContent = 'VALIDATING MODEL…';
  try {
    let res;
    if (selectedModelFile.name.toLowerCase().endsWith('.onnx')) {
      const buf = new Uint8Array(await selectedModelFile.arrayBuffer());
      const headers = {
        'Content-Type': 'application/octet-stream',
        'X-Model-Name': $('#onnx-name').value.trim() || selectedModelFile.name,
        'X-Model-Task': $('#onnx-task').value,
        'X-Output-Name': $('#onnx-output').value.trim() || 'prediction',
      };
      const fNames = $('#onnx-features').value.trim();
      if (fNames) headers['X-Feature-Names'] = fNames;
      res = await api('/api/model/upload', undefined, buf, headers);
    } else {
      const parsed = JSON.parse(await selectedModelFile.text());
      res = await api('/api/model/upload', parsed);
    }
    setModelStatus(`Protected and deployed ${res.model.name} (${res.model.format}) · ID ${res.model.model_id}. Original inference preserved.`, 'ok');
    selectedModelFile = null;
    modelFile.value = '';
    onnxMetaBox.hidden = true;
    await refreshDeployedModel();
  } catch (e) {
    setModelStatus(`Upload rejected: ${e.message}`, 'error');
  } finally {
    uploadBtn.disabled = !selectedModelFile;
    uploadBtn.textContent = 'PROTECT THIS MODEL →';
  }
});

$('#predict-model').addEventListener('click', async () => {
  const fields = $('#prediction-fields');
  const count = Number(fields.dataset.count || 0);
  const values = [];
  for (let i = 0; i < count; i++) {
    const raw = $(`#feature-${i}`).value;
    const n = Number(raw);
    if (raw === '' || !Number.isFinite(n)) {
      setModelStatus('Enter a finite numeric value for every feature.', 'error');
      return;
    }
    values.push(n);
  }
  const out = $('#inference-result');
  out.textContent = 'Calling the protected model…';
  try {
    const response = await api('/gateway/predict', { features: values });
    out.textContent = JSON.stringify(response, null, 2);
    setModelStatus(
      `Prediction completed · policy: ${response.policy_action} · request ID ${response.request_id} (${response.latency_ms} ms).`,
      'ok'
    );
    await refreshAudit();
  } catch (e) {
    out.textContent = JSON.stringify(e.payload || { error: e.message }, null, 2);
    setModelStatus(`Prediction rejected (${e.status || 'error'}): ${e.message}`, 'error');
    await refreshAudit();
  }
});

$('#restore-model').addEventListener('click', async () => {
  try {
    await api('/api/model/reset', {});
    $('#inference-result').textContent = 'Demo teacher restored.';
    await refreshDeployedModel();
  } catch (e) {
    setModelStatus(e.message, 'error');
  }
});

const apiKeyInput = $('#api-access-key');
apiKeyInput.value = sessionStorage.getItem('modelguard_api_key') || '';
const operatorKeyInput = $('#operator-access-key');
operatorKeyInput.value = sessionStorage.getItem('modelguard_operator_key') || '';
$('#save-operator-key').addEventListener('click', async () => {
  const key = operatorKeyInput.value.trim();
  if (key) sessionStorage.setItem('modelguard_operator_key', key);
  else sessionStorage.removeItem('modelguard_operator_key');
  setPolicyReadOnly(!key, key ? 'Operator key saved for this tab.' : 'Read only: set operator credentials to change policy.');
  showToast(key ? 'Operator key saved for this tab' : 'Operator key cleared');
});
$('#save-api-key').addEventListener('click', async () => {
  const key = apiKeyInput.value.trim();
  if (key) sessionStorage.setItem('modelguard_api_key', key);
  else sessionStorage.removeItem('modelguard_api_key');
  showToast(key ? 'Bearer key saved for this tab' : 'Bearer key cleared');
  await refresh();
  await refreshDeployedModel();
});

// Original vs Protected Parity Panel
const parityStatus = $('#parity-status');
const runParityBtn = $('#run-parity');

function setParityPayload(obj, label) {
  if (!obj || !Array.isArray(obj.rows) || !obj.rows.length) {
    parityStatus.textContent = 'Parity JSON must include a non-empty "rows" array.';
    parityStatus.className = 'model-status error';
    runParityBtn.disabled = true;
    return;
  }
  parityPayload = obj;
  if (obj.rtol !== undefined) $('#parity-rtol').value = obj.rtol;
  if (obj.atol !== undefined) $('#parity-atol').value = obj.atol;
  parityStatus.textContent = `Loaded ${obj.rows.length} parity reference rows from ${label}. Click RUN PARITY CHECK to verify protected API outputs.`;
  parityStatus.className = 'model-status ok';
  runParityBtn.disabled = false;
}

$('#parity-file').addEventListener('change', async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  try {
    const parsed = JSON.parse(await file.text());
    setParityPayload(parsed, file.name);
  } catch (err) {
    parityStatus.textContent = `Invalid parity JSON: ${err.message}`;
    parityStatus.className = 'model-status error';
  }
});

$('#load-stock-parity').addEventListener('click', async () => {
  try {
    const res = await fetch('examples/stock_price_linear_parity.json');
    if (!res.ok) throw Error(`Failed (${res.status})`);
    setParityPayload(await res.json(), 'examples/stock_price_linear_parity.json (illustrative fixture)');
  } catch (err) {
    parityStatus.textContent = `Could not load stock parity fixture: ${err.message}`;
    parityStatus.className = 'model-status error';
  }
});

runParityBtn.addEventListener('click', async () => {
  if (!parityPayload) return;
  runParityBtn.disabled = true;
  runParityBtn.textContent = 'RUNNING PARITY…';
  try {
    const rtol = Number($('#parity-rtol').value);
    const atol = Number($('#parity-atol').value);
    const report = await api('/api/parity', { rows: parityPayload.rows, rtol, atol });
    parityStatus.textContent = `Parity run ${report.parity_run_id} (${report.model_name}): ${report.passed_rows}/${report.total_rows} passed (${report.pass_rate}%) · max abs diff ${report.max_abs_diff} · mean abs diff ${report.mean_abs_diff}.`;
    parityStatus.className = `model-status ${report.all_passed ? 'ok' : 'error'}`;
    const summary = $('#parity-summary');
    summary.hidden = false;
    summary.innerHTML = `<span><b>RUN ID:</b> <code>${esc(report.parity_run_id)}</code></span><span><b>MODEL ID:</b> <code>${esc(report.model_id)}</code></span><span><b>PASS RATE:</b> ${esc(report.pass_rate)}%</span><span><b>MAX DIFF:</b> ${esc(report.max_abs_diff)}</span><span><b>TOLERANCE:</b> rtol=${esc(report.rtol)}, atol=${esc(report.atol)}</span>`;
    $('#parity-table-wrap').hidden = false;
    $('#parity-rows').innerHTML = report.rows
      .map(
        (r) =>
          `<tr><td>#${r.row_index + 1}</td><td class="mono">${esc(JSON.stringify(r.expected_prediction))}</td><td class="mono">${esc(JSON.stringify(r.actual_prediction))}</td><td class="mono">${r.abs_diff != null ? esc(r.abs_diff) : '—'}</td><td><span class="status-pill ${r.passed ? '' : 'flagged'}">${r.passed ? 'PASS' : esc(r.reason || 'FAIL')}</span></td></tr>`
      )
      .join('');
    await refreshAudit();
  } catch (err) {
    parityStatus.textContent = `Parity check failed: ${err.message}`;
    parityStatus.className = 'model-status error';
  } finally {
    runParityBtn.disabled = false;
    runParityBtn.textContent = 'RUN PARITY CHECK →';
  }
});

$('#refresh-audit').addEventListener('click', refreshAudit);

refresh();
refreshDeployedModel();

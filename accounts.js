const $ = (selector) => document.querySelector(selector);
const state = { models: [], user: null, limits: null };

const FRIENDLY_NAMES = {
  'distilbert-sst2-sentiment': 'Sentence Mood Checker (Positive / Negative)',
  'distilroberta-sentfin-onnx': 'Financial Headline Checker',
  'roberta-go-emotions-onnx': 'Emotion Checker (28 feelings)',
  'student-outcome-demo': 'Student pass example',
  'illustrative-price-formula': 'Sample Price Calculator',
};

const FRIENDLY_DESC = {
  'distilbert-sst2-sentiment': 'Type any English sentence to check if it sounds positive or negative.',
  'distilroberta-sentfin-onnx': 'Paste a short financial news headline to check if it sounds positive, neutral, or negative.',
  'roberta-go-emotions-onnx': 'Type a short message to see which emotion words stand out most.',
  'student-outcome-demo': 'Try four details from the server-provided ranges. This example is less accurate than always guessing pass on its held-out records.',
  'illustrative-price-formula': 'Enter sample price numbers to try a simple arithmetic calculator example.',
};

const FRIENDLY_FIELDS = {
  attendance: 'Attendance (0 to 1)',
  practice: 'Practice (0 to 1)',
  prior_score: 'Previous score (0 to 1)',
  sleep_hours: 'Sleep hours (0 to 1)',
  age: 'Age (years)',
  studytime: 'Weekly study time (category)',
  failures: 'Past class failures',
  absences: 'Absences (days)',
  open_price: 'Open price',
  high_price: 'High price',
  low_price: 'Low price',
  volume_millions: 'Volume (millions)',
};

const FRIENDLY_EVENTS = {
  account_created: 'Account created',
  login: 'Signed in',
  password_upgraded: 'Password security upgraded',
  risk_warning: 'Activity reminder',
  risk_throttled: 'Slowed down temporarily',
  review_required: 'Paused for a quick check',
  status_changed: 'Account status updated',
  role_changed: 'Account permissions updated',
  appeal_submitted: 'Review note sent',
  appeal_updated: 'Review note answered',
  sessions_revoked: 'Signed out on all devices',
  model_access_updated: 'Model access updated',
};

async function api(path, { method = 'GET', body, adminKey } = {}) {
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (adminKey) headers.Authorization = `Bearer ${adminKey}`;
  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try { data = await response.json(); } catch { data = { error: 'Could not reach the server. Please try again.' }; }
  if (!response.ok) throw Object.assign(new Error(data.error || 'Something went wrong. Please try again.'), { status: response.status, data });
  return data;
}

function setMessage(el, text, kind = '') {
  el.textContent = text || '';
  el.className = `message ${kind}`.trim();
}

function updateAccount(user) {
  state.user = user;
  $('#auth-panel').hidden = Boolean(user);
  $('#portal-panel').hidden = !user;
  if (!user) return;
  $('#welcome-name').textContent = `Hi, ${user.name}`;
  $('#remaining-count').textContent = user.queries_remaining;
  if (state.limits) {
    $('#quota-summary').textContent = `Daily limit: ${state.limits.daily_limit} tries · Speed limit: ${state.limits.minute_limit} per minute`;
  }
  const status = user.status;
  const risk = user.risk_level || 'normal';
  let statusText = 'Your account is active and ready to use.';
  let headerNote = 'Ready to try any available model below.';
  if (status === 'active' && risk === 'warn') {
    statusText = 'Everything still works. We noticed similar inputs and are keeping an eye on it.';
  } else if (status === 'active' && risk === 'throttle') {
    statusText = 'Temporarily slowed down due to repeated inputs. You can keep using the models more slowly.';
  } else if (status === 'review') {
    statusText = 'Paused for a quick check after repeated inputs. This can be a mistake — send a short note below to ask for access back.';
    headerNote = 'Temporarily paused for review.';
    const det = $('#appeal-details');
    if (det) det.open = true;
  } else if (status === 'suspended') {
    statusText = 'Access is paused. Send a short note below if you would like the owner to review your account.';
    headerNote = 'Account paused.';
    const det = $('#appeal-details');
    if (det) det.open = true;
  }
  $('#account-state').textContent = headerNote;
  const review = $('#review-status');
  review.textContent = statusText;
  review.className = `status-box ${status}`;
  const disabled = status !== 'active';
  $('#predict-button').disabled = disabled;
  $('#model-select').disabled = disabled;
  renderEvents();
  renderAppeals();
}

async function refreshMe() {
  const data = await api('/api/account/me');
  updateAccount(data.user);
}

function friendlyName(model) {
  return FRIENDLY_NAMES[model.id] || model.name;
}

function friendlyDesc(model) {
  return FRIENDLY_DESC[model.id] || model.description;
}

function renderModels() {
  const select = $('#model-select');
  select.replaceChildren();
  if (!state.models.length) {
    const option = document.createElement('option');
    option.value = '';
    option.textContent = 'No models available yet';
    option.disabled = true;
    select.append(option);
    $('#model-description').textContent = 'No models are ready right now.';
    $('#model-meta').hidden = true;
    return;
  }
  for (const model of state.models) {
    const option = document.createElement('option');
    option.value = model.id;
    let suffix = '';
    if (model.access_allowed === false) suffix = ' — no access';
    else if (model.available === false) suffix = ' — not installed yet';
    option.textContent = `${friendlyName(model)}${suffix}`;
    option.disabled = model.access_allowed === false || model.available === false;
    select.append(option);
  }
  const firstEnabled = [...select.options].find(opt => !opt.disabled);
  if (firstEnabled) select.value = firstEnabled.value;
  renderFeatures();
}

function renderModelMeta(model) {
  const box = $('#model-meta');
  if (!box) return;
  box.replaceChildren();
  if (!model) { box.hidden = true; return; }
  box.hidden = false;

  const strip = document.createElement('div');
  strip.className = 'simple-strip';

  const statusPill = document.createElement('span');
  if (model.access_allowed === false) {
    statusPill.className = 'pill off';
    statusPill.textContent = 'No access';
  } else if (model.available === false) {
    statusPill.className = 'pill warn';
    statusPill.textContent = 'Not installed yet';
  } else {
    statusPill.className = 'pill ok';
    statusPill.textContent = 'Ready to use';
  }

  const priv = document.createElement('span');
  priv.className = 'subtle';
  priv.textContent = 'We do not save what you type or enter.';
  if (model.privacy_note) {
    const privacy = document.createElement('span');
    privacy.className = 'subtle';
    privacy.textContent = model.privacy_note;
    strip.append(statusPill, priv, privacy);
  } else {
    strip.append(statusPill, priv);
  }
  box.append(strip);
  if (model.quality_metrics) {
    const quality = document.createElement('p');
    quality.className = 'subtle';
    quality.textContent = `Small held-out check: ${model.quality_metrics.accuracy_pct}% correct; always guessing pass got ${model.quality_metrics.baseline_accuracy_pct}% (${model.quality_metrics.holdout_rows} records). This is an example, not a reliable student assessment.`;
    box.append(quality);
  }
  if (model.limitation_note && !model.quality_metrics) {
    const limitation = document.createElement('p');
    limitation.className = 'subtle';
    limitation.textContent = model.limitation_note;
    box.append(limitation);
  }

  // Tuck technical details inside a collapsed drawer so normal users stay clutter-free
  if (model.source_url || model.license) {
    const details = document.createElement('details');
    details.className = 'tiny-details';
    const summary = document.createElement('summary');
    summary.textContent = 'About this model';
    details.append(summary);
    const body = document.createElement('p');
    body.className = 'subtle';
    const parts = [];
    if (model.approx_size_mb) parts.push(`Size: ~${model.approx_size_mb} MB`);
    if (model.license) parts.push(`License: ${model.license}`);
    body.textContent = parts.join(' · ');
    if (model.source_url) {
      const a = document.createElement('a');
      a.href = model.source_url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.textContent = 'View source page';
      body.append(' · ', a);
    }
    details.append(body);
    box.append(details);
  }
}

function renderFeatures() {
  const model = state.models.find(item => item.id === $('#model-select').value) || state.models[0];
  const holder = $('#feature-fields');
  holder.replaceChildren();
  const vis = $('#prediction-visual');
  if (vis) { vis.hidden = true; vis.replaceChildren(); }
  $('#prediction-result').hidden = true;
  if (!model) { renderModelMeta(null); return; }
  $('#model-description').textContent = friendlyDesc(model);
  renderModelMeta(model);
  const isText = model.task === 'text_classification' || model.task === 'text_multilabel_classification';
  if (isText) {
    const label = document.createElement('label');
    label.style.gridColumn = '1 / -1';
    label.textContent = 'Type your text';
    const textarea = document.createElement('textarea');
    textarea.id = 'text-model-input';
    textarea.rows = 3;
    textarea.maxLength = 1000;
    textarea.required = true;
    textarea.placeholder = 'Write a short sentence here…';
    textarea.value = model.examples?.[0] || '';
    label.append(textarea);
    holder.append(label);
    return;
  }
  const schema = Array.isArray(model.input_schema) ? model.input_schema : null;
  model.feature_names.forEach((name, index) => {
    const field = schema?.[index];
    const label = document.createElement('label');
    label.textContent = field ? `${field.label} (${field.minimum}–${field.maximum} ${field.unit})` : (FRIENDLY_FIELDS[name] || name.replaceAll('_', ' '));
    const input = document.createElement('input');
    input.type = 'number';
    input.step = String(field?.step ?? 'any');
    input.required = true;
    input.value = field?.example ?? model.examples[index];
    input.dataset.featureIndex = String(index);
    input.dataset.featureName = name;
    if (field) {
      input.min = String(field.minimum);
      input.max = String(field.maximum);
    } else {
      if (model.minimum !== null && model.minimum !== undefined) input.min = String(model.minimum);
      if (model.maximum !== null && model.maximum !== undefined) input.max = String(model.maximum);
    }
    label.append(input);
    holder.append(label);
  });
}

function renderFriendlyAnswer(prediction, model) {
  const vis = $('#prediction-visual');
  const rawBox = $('#prediction-result');
  vis.replaceChildren();
  rawBox.hidden = true;
  vis.hidden = false;

  if (prediction.post_processing === 'sigmoid' && Array.isArray(prediction.top_scores)) {
    const title = document.createElement('div');
    title.className = 'answer-title';
    const active = prediction.active_labels || [];
    title.textContent = active.length
      ? `Main tone: ${active.map(x => x.label).join(', ')}`
      : 'No strong emotion stood out';
    const bars = document.createElement('div');
    bars.className = 'score-bars';
    for (const item of prediction.top_scores) {
      const row = document.createElement('div');
      row.className = 'score-row';
      const lbl = document.createElement('span'); lbl.textContent = item.label;
      const track = document.createElement('div'); track.className = 'score-track';
      const fill = document.createElement('div'); fill.className = 'score-fill';
      fill.style.width = `${Math.max(2, Math.min(100, Math.round(item.score * 100)))}%`;
      track.append(fill);
      const val = document.createElement('span'); val.className = 'score-val';
      val.textContent = `${Math.round(item.score * 100)}%`;
      row.append(lbl, track, val);
      bars.append(row);
    }
    const note = document.createElement('p');
    note.className = 'answer-note';
    note.textContent = 'This only guesses the tone of the words — not someone’s real feelings or mental health.';
    vis.append(title, bars, note);
    return;
  }

  const label = prediction.label ?? prediction.prediction;
  const title = document.createElement('div');
  title.className = 'answer-title';
  if (typeof label === 'number') {
    title.textContent = `Answer: ${label.toFixed(2)}`;
  } else {
    const pretty = String(label).charAt(0).toUpperCase() + String(label).slice(1).toLowerCase();
    title.textContent = `Answer: ${pretty}`;
  }
  vis.append(title);

  if (typeof prediction.score === 'number') {
    const pct = Math.round(prediction.score * 100);
    const barWrap = document.createElement('div');
    barWrap.className = 'score-row single';
    const lbl = document.createElement('span'); lbl.textContent = 'Confidence';
    const track = document.createElement('div'); track.className = 'score-track';
    const fill = document.createElement('div'); fill.className = 'score-fill';
    fill.style.width = `${Math.max(2, Math.min(100, pct))}%`;
    track.append(fill);
    const val = document.createElement('span'); val.className = 'score-val';
    val.textContent = `${pct}%`;
    barWrap.append(lbl, track, val);
    vis.append(barWrap);
  }

  const note = document.createElement('p');
  note.className = 'answer-note';
  note.textContent = model.runtime === 'local_onnx'
    ? 'Automatic AI guess — it can be wrong.'
    : 'Practice example only — not real-world advice.';
  vis.append(note);
}

async function renderEvents() {
  if (!state.user) return;
  const list = $('#event-list');
  list.replaceChildren();
  try {
    const data = await api('/api/account/events');
    if (!data.events.length) {
      const li = document.createElement('li'); li.textContent = 'No activity yet.'; list.append(li); return;
    }
    for (const event of data.events) {
      const li = document.createElement('li');
      const time = document.createElement('time');
      time.textContent = new Date(event.created_at * 1000).toLocaleString();
      const detail = document.createElement('span');
      detail.textContent = FRIENDLY_EVENTS[event.event_type] || event.event_type.replaceAll('_', ' ');
      li.append(time, detail); list.append(li);
    }
  } catch (error) {
    const li = document.createElement('li'); li.textContent = error.message; list.append(li);
  }
}

async function renderAppeals() {
  if (!state.user) return;
  const list = $('#appeal-list');
  if (!list) return;
  list.replaceChildren();
  try {
    const data = await api('/api/account/appeals');
    if (!data.appeals.length) {
      const li = document.createElement('li'); li.textContent = 'No notes sent yet.'; list.append(li); return;
    }
    for (const appeal of data.appeals) {
      const li = document.createElement('li');
      const time = document.createElement('time');
      time.textContent = new Date(appeal.created_at * 1000).toLocaleString();
      const detail = document.createElement('span');
      const stateWord = appeal.status === 'open' ? 'Waiting' : (appeal.status === 'resolved' ? 'Approved' : 'Closed');
      const note = appeal.resolution_note ? ` — Reply: ${appeal.resolution_note}` : '';
      detail.textContent = `${stateWord}: ${appeal.message}${note}`;
      li.append(time, detail); list.append(li);
    }
  } catch (error) {
    const li = document.createElement('li'); li.textContent = error.message; list.append(li);
  }
}

$('#appeal-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const message = $('#appeal-message').value;
  setMessage($('#appeal-feedback'), 'Sending…');
  try {
    await api('/api/account/appeal', { method: 'POST', body: { message } });
    event.currentTarget.reset();
    setMessage($('#appeal-feedback'), 'Note sent! An owner can review it soon.', 'success');
    await renderAppeals();
    await renderEvents();
  } catch (error) {
    setMessage($('#appeal-feedback'), error.message, 'error');
  }
});

$('#model-select').addEventListener('change', renderFeatures);

$('#register-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  setMessage($('#auth-message'), 'Creating your account…');
  try {
    await api('/api/account/register', { method: 'POST', body: Object.fromEntries(form) });
    setMessage($('#auth-message'), 'Account created. Welcome!', 'success');
    await refreshMe();
  } catch (error) { setMessage($('#auth-message'), error.message, 'error'); }
});

$('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  setMessage($('#auth-message'), 'Signing in…');
  try {
    await api('/api/account/login', { method: 'POST', body: Object.fromEntries(form) });
    event.currentTarget.reset();
    setMessage($('#auth-message'), 'Signed in.', 'success');
    await refreshMe();
  } catch (error) { setMessage($('#auth-message'), error.message, 'error'); }
});

$('#logout-button').addEventListener('click', async () => {
  try { await api('/api/account/logout', { method: 'POST', body: {} }); }
  finally { updateAccount(null); }
});

$('#predict-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!state.user || state.user.status !== 'active') return;
  const model = state.models.find(item => item.id === $('#model-select').value);
  if (!model) return;
  const isTextTask = model.task === 'text_classification' || model.task === 'text_multilabel_classification';
  const payload = isTextTask
    ? { model_id: model.id, text: $('#text-model-input')?.value || '' }
    : model.input_schema
      ? { model_id: model.id, input_values: Object.fromEntries([...$('#feature-fields').querySelectorAll('input')].map(input => [input.dataset.featureName, Number(input.value)])) }
      : { model_id: model.id, features: [...$('#feature-fields').querySelectorAll('input')].map(input => Number(input.value)) };
  $('#predict-button').disabled = true;
  $('#prediction-result').hidden = true;
  $('#prediction-visual').hidden = true;
  setMessage($('#predict-message'), 'Checking…');
  try {
    const data = await api('/api/account/predict', { method: 'POST', body: payload });
    renderFriendlyAnswer(data.prediction, model);
    let msg = `${data.queries_remaining} tries left today.`;
    if (data.risk_level === 'warn') msg += ' Heads up: similar inputs detected.';
    if (data.risk_level === 'throttle') msg += ' Slowed down briefly due to repeated inputs.';
    setMessage($('#predict-message'), msg, 'success');
    await refreshMe();
  } catch (error) {
    setMessage($('#predict-message'), error.message, 'error');
    if (error.data?.account_status) await refreshMe();
  } finally { $('#predict-button').disabled = state.user?.status !== 'active'; }
});

$('#load-review').addEventListener('click', loadAdmin);
async function loadAdmin() {
  const key = $('#admin-key').value || undefined;
  setMessage($('#admin-message'), 'Loading…');
  try {
    const [data, appealsData, auditData] = await Promise.all([
      api('/api/admin/accounts', { adminKey: key }),
      api('/api/admin/appeals', { adminKey: key }),
      api('/api/admin/audit', { adminKey: key }),
    ]);
    const holder = $('#admin-list'); holder.replaceChildren();
    for (const account of data.accounts) {
      const row = document.createElement('div'); row.className = 'admin-row';
      const info = document.createElement('div');
      const title = document.createElement('strong'); title.textContent = `${account.name} (${account.email})`;
      const meta = document.createElement('small');
      const stLabel = account.status === 'active' ? 'Active' : (account.status === 'review' ? 'Needs review' : 'Paused');
      meta.textContent = stLabel;
      info.append(title, meta);
      const actions = document.createElement('div'); actions.className = 'admin-actions';
      for (const [status, label] of [['active', 'Allow'], ['review', 'Hold for review'], ['suspended', 'Pause']]) {
        const button = document.createElement('button'); button.className = 'button secondary'; button.type = 'button'; button.textContent = label;
        button.addEventListener('click', () => changeAccountStatus(account.id, status));
        actions.append(button);
      }
      row.append(info, actions); holder.append(row);
    }
    const appealsHolder = $('#admin-appeals'); appealsHolder.replaceChildren();
    if (!appealsData.appeals.length) {
      const empty = document.createElement('p'); empty.className = 'subtle'; empty.textContent = 'No review notes yet.'; appealsHolder.append(empty);
    } else {
      for (const appeal of appealsData.appeals) {
        const row = document.createElement('div'); row.className = 'admin-row';
        const info = document.createElement('div');
        const title = document.createElement('strong'); title.textContent = `${appeal.account_email} (${appeal.status === 'open' ? 'Waiting' : appeal.status})`;
        const meta = document.createElement('small'); meta.textContent = appeal.message;
        info.append(title, meta);
        const actions = document.createElement('div'); actions.className = 'admin-actions';
        if (appeal.status === 'open') {
          const approveBtn = document.createElement('button'); approveBtn.className = 'button secondary'; approveBtn.type = 'button'; approveBtn.textContent = 'Approve & allow';
          approveBtn.addEventListener('click', () => resolveAppeal(appeal.id, 'resolved', 'active'));
          const rejectBtn = document.createElement('button'); rejectBtn.className = 'button secondary'; rejectBtn.type = 'button'; rejectBtn.textContent = 'Keep paused';
          rejectBtn.addEventListener('click', () => resolveAppeal(appeal.id, 'rejected', ''));
          actions.append(approveBtn, rejectBtn);
        }
        row.append(info, actions); appealsHolder.append(row);
      }
    }
    const auditHolder = $('#admin-audit'); auditHolder.replaceChildren();
    for (const ev of auditData.events.slice(0, 15)) {
      const li = document.createElement('li');
      const time = document.createElement('time'); time.textContent = new Date(ev.created_at * 1000).toLocaleString();
      const span = document.createElement('span');
      span.textContent = `${ev.action_type.replaceAll('_', ' ')}: ${ev.new_value || ''} ${ev.reason ? `(${ev.reason})` : ''}`;
      li.append(time, span); auditHolder.append(li);
    }
    setMessage($('#admin-message'), `Loaded ${data.accounts.length} account(s).`, 'success');
  } catch (error) { setMessage($('#admin-message'), error.message, 'error'); }
}

async function resolveAppeal(appealId, decision, newAccountStatus) {
  const note = window.prompt('Short reply (optional):') || '';
  const key = $('#admin-key').value || undefined;
  try {
    await api('/api/admin/appeals/resolve', {
      method: 'POST',
      adminKey: key,
      body: { appeal_id: appealId, decision, resolution_note: note, new_account_status: newAccountStatus },
    });
    setMessage($('#admin-message'), 'Updated.', 'success');
    await loadAdmin();
    await refreshMe();
  } catch (error) { setMessage($('#admin-message'), error.message, 'error'); }
}

async function changeAccountStatus(accountId, status) {
  const note = window.prompt('Short reason (optional):') || '';
  const key = $('#admin-key').value || undefined;
  try {
    await api('/api/admin/account-status', { method: 'POST', adminKey: key, body: { account_id: accountId, status, note } });
    setMessage($('#admin-message'), 'Account updated.', 'success');
    await loadAdmin();
    await refreshMe();
  } catch (error) { setMessage($('#admin-message'), error.message, 'error'); }
}

(async function init() {
  try {
    const [models] = await Promise.all([api('/api/account/models'), refreshMe()]);
    state.models = models.models;
    state.limits = models.limits || null;
    renderModels();
    if (state.user) updateAccount(state.user);
  } catch (error) { setMessage($('#auth-message'), 'Could not connect to the local server.', 'error'); }
})();

const $ = (selector) => document.querySelector(selector);
const state = { models: [], user: null, limits: null };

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
  try { data = await response.json(); } catch { data = { error: 'Unexpected server response.' }; }
  if (!response.ok) throw Object.assign(new Error(data.error || `Request failed (${response.status})`), { status: response.status, data });
  return data;
}

function setMessage(el, text, kind = '') {
  el.textContent = text || '';
  el.className = `message ${kind}`.trim();
}

function updateAccount(user) {
  state.user = user;
  const authPanel = $('#auth-panel');
  const portal = $('#portal-panel');
  authPanel.hidden = Boolean(user);
  portal.hidden = !user;
  if (!user) return;
  $('#welcome-name').textContent = `Hello, ${user.name}`;
  $('#remaining-count').textContent = user.queries_remaining;
  if (state.limits) {
    $('#quota-summary').textContent = `Configured caps: ${state.limits.daily_limit} requests per rolling day and ${state.limits.minute_limit} per minute (reduced to ${state.limits.throttle_minute_limit}/min when throttled).`;
  }
  const status = user.status;
  const risk = user.risk_level || 'normal';
  const roleLabel = user.role || 'user';
  const statusText = status === 'active'
    ? (risk === 'normal'
        ? `Account active (${roleLabel}). This demo does not verify real-world identity.`
        : `Account active (${roleLabel}) · risk signal: ${risk}. ${risk === 'throttle' ? 'Minute quota is temporarily reduced.' : 'Activity is being monitored.'} Alerts are not proof of misuse.`)
    : status === 'review'
      ? `Temporary review hold: ${user.review_reason || 'activity needs a human check'}. This may be a false alarm — you can submit a review request below.`
      : `Access suspended: ${user.review_reason || 'contact the project operator or submit a review request below'}.`;
  $('#account-state').textContent = statusText;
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

function renderModels() {
  const select = $('#model-select');
  select.replaceChildren();
  for (const model of state.models) {
    const option = document.createElement('option');
    option.value = model.id;
    const accessNote = model.access_allowed === false ? ' (no access)' : '';
    option.textContent = `${model.name} · ${model.task}${accessNote}`;
    option.disabled = model.access_allowed === false;
    select.append(option);
  }
  renderFeatures();
}

function renderFeatures() {
  const model = state.models.find(item => item.id === $('#model-select').value) || state.models[0];
  const holder = $('#feature-fields');
  holder.replaceChildren();
  if (!model) return;
  $('#model-description').textContent = model.description;
  if (model.task === 'text_classification') {
    const label = document.createElement('label');
    label.style.gridColumn = '1 / -1';
    label.textContent = 'Input text (not stored in database)';
    const textarea = document.createElement('textarea');
    textarea.id = 'text-model-input';
    textarea.rows = 3;
    textarea.maxLength = 1000;
    textarea.required = true;
    textarea.value = model.examples?.[0] || '';
    textarea.style.width = '100%';
    textarea.style.boxSizing = 'border-box';
    label.append(textarea);
    holder.append(label);
    return;
  }
  model.feature_names.forEach((name, index) => {
    const label = document.createElement('label');
    label.textContent = name.replaceAll('_', ' ');
    const input = document.createElement('input');
    input.type = 'number';
    input.step = 'any';
    input.required = true;
    input.value = model.examples[index];
    input.dataset.featureIndex = String(index);
    if (model.minimum !== null) input.min = String(model.minimum);
    if (model.maximum !== null) input.max = String(model.maximum);
    label.append(input);
    holder.append(label);
  });
}

async function renderEvents() {
  if (!state.user) return;
  const list = $('#event-list');
  list.replaceChildren();
  try {
    const data = await api('/api/account/events');
    if (!data.events.length) {
      const li = document.createElement('li'); li.textContent = 'No recent account events.'; list.append(li); return;
    }
    for (const event of data.events) {
      const li = document.createElement('li');
      const time = document.createElement('time');
      time.textContent = new Date(event.created_at * 1000).toLocaleString();
      const detail = document.createElement('span');
      detail.textContent = `${event.event_type.replaceAll('_', ' ')} — ${event.details}`;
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
      const li = document.createElement('li'); li.textContent = 'No review requests submitted.'; list.append(li); return;
    }
    for (const appeal of data.appeals) {
      const li = document.createElement('li');
      const time = document.createElement('time');
      time.textContent = new Date(appeal.created_at * 1000).toLocaleString();
      const detail = document.createElement('span');
      const note = appeal.resolution_note ? ` · Operator note: ${appeal.resolution_note}` : '';
      detail.textContent = `[${appeal.status}] ${appeal.message}${note}`;
      li.append(time, detail); list.append(li);
    }
  } catch (error) {
    const li = document.createElement('li'); li.textContent = error.message; list.append(li);
  }
}

$('#appeal-form')?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const message = $('#appeal-message').value;
  setMessage($('#appeal-feedback'), 'Submitting review request…');
  try {
    await api('/api/account/appeal', { method: 'POST', body: { message } });
    event.currentTarget.reset();
    setMessage($('#appeal-feedback'), 'Review request submitted for an operator.', 'success');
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
  setMessage($('#auth-message'), 'Creating your demo account…');
  try {
    const data = await api('/api/account/register', { method: 'POST', body: Object.fromEntries(form) });
    setMessage($('#auth-message'), 'Account created. You are signed in.', 'success');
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
  const payload = model.task === 'text_classification'
    ? { model_id: model.id, text: $('#text-model-input')?.value || '' }
    : { model_id: model.id, features: [...$('#feature-fields').querySelectorAll('input')].map(input => Number(input.value)) };
  $('#predict-button').disabled = true;
  $('#prediction-result').hidden = true;
  setMessage($('#predict-message'), 'Running the model…');
  try {
    const data = await api('/api/account/predict', { method: 'POST', body: payload });
    $('#prediction-result').textContent = JSON.stringify(data.prediction, null, 2);
    $('#prediction-result').hidden = false;
    const riskHint = data.risk_note ? ` Warning: ${data.risk_note}.` : '';
    setMessage($('#predict-message'), `${data.queries_remaining} demo requests remain in the rolling 24-hour allowance.${riskHint} ${data.monitoring_note}`, 'success');
    await refreshMe();
  } catch (error) {
    setMessage($('#predict-message'), error.message, 'error');
    if (error.data?.account_status) await refreshMe();
  } finally { $('#predict-button').disabled = state.user?.status !== 'active'; }
});

$('#load-review').addEventListener('click', loadAdmin);
async function loadAdmin() {
  const key = $('#admin-key').value || undefined;
  setMessage($('#admin-message'), 'Loading accounts, appeals, and audit trail…');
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
      const title = document.createElement('strong'); title.textContent = `${account.name} · ${account.email}`;
      const meta = document.createElement('small');
      meta.textContent = `role=${account.role || 'user'} · status=${account.status} · risk=${account.risk_level || 'normal'}${account.review_reason ? ` — ${account.review_reason}` : ''}`;
      info.append(title, meta);
      const actions = document.createElement('div'); actions.className = 'admin-actions';
      for (const [status, label] of [['active', 'Restore access'], ['review', 'Keep in review'], ['suspended', 'Suspend']]) {
        const button = document.createElement('button'); button.className = 'button secondary'; button.type = 'button'; button.textContent = label;
        button.addEventListener('click', () => changeAccountStatus(account.id, status));
        actions.append(button);
      }
      row.append(info, actions); holder.append(row);
    }
    const appealsHolder = $('#admin-appeals'); appealsHolder.replaceChildren();
    if (!appealsData.appeals.length) {
      const empty = document.createElement('p'); empty.className = 'subtle'; empty.textContent = 'No appeal requests.'; appealsHolder.append(empty);
    } else {
      for (const appeal of appealsData.appeals) {
        const row = document.createElement('div'); row.className = 'admin-row';
        const info = document.createElement('div');
        const title = document.createElement('strong'); title.textContent = `${appeal.account_email} · [${appeal.status}]`;
        const meta = document.createElement('small'); meta.textContent = appeal.message + (appeal.resolution_note ? ` · Note: ${appeal.resolution_note}` : '');
        info.append(title, meta);
        const actions = document.createElement('div'); actions.className = 'admin-actions';
        if (appeal.status === 'open') {
          const approveBtn = document.createElement('button'); approveBtn.className = 'button secondary'; approveBtn.type = 'button'; approveBtn.textContent = 'Resolve & restore';
          approveBtn.addEventListener('click', () => resolveAppeal(appeal.id, 'resolved', 'active'));
          const rejectBtn = document.createElement('button'); rejectBtn.className = 'button secondary'; rejectBtn.type = 'button'; rejectBtn.textContent = 'Reject';
          rejectBtn.addEventListener('click', () => resolveAppeal(appeal.id, 'rejected', ''));
          actions.append(approveBtn, rejectBtn);
        }
        row.append(info, actions); appealsHolder.append(row);
      }
    }
    const auditHolder = $('#admin-audit'); auditHolder.replaceChildren();
    for (const ev of auditData.events.slice(0, 20)) {
      const li = document.createElement('li');
      const time = document.createElement('time'); time.textContent = new Date(ev.created_at * 1000).toLocaleString();
      const span = document.createElement('span');
      span.textContent = `${ev.actor_label} · ${ev.action_type} (${ev.prior_value || '—'} → ${ev.new_value || '—'}) ${ev.reason || ''}`;
      li.append(time, span); auditHolder.append(li);
    }
    setMessage($('#admin-message'), `Loaded ${data.accounts.length} account(s) and ${appealsData.appeals.length} appeal(s). Review flags are not proof of misuse.`, 'success');
  } catch (error) { setMessage($('#admin-message'), error.message, 'error'); }
}

async function resolveAppeal(appealId, decision, newAccountStatus) {
  const note = window.prompt(`Optional resolution note for “${decision}”:`) || '';
  const key = $('#admin-key').value || undefined;
  try {
    await api('/api/admin/appeals/resolve', {
      method: 'POST',
      adminKey: key,
      body: { appeal_id: appealId, decision, resolution_note: note, new_account_status: newAccountStatus },
    });
    setMessage($('#admin-message'), `Appeal marked ${decision}.`, 'success');
    await loadAdmin();
    await refreshMe();
  } catch (error) { setMessage($('#admin-message'), error.message, 'error'); }
}

async function changeAccountStatus(accountId, status) {
  const note = window.prompt(`Optional reason for setting this account to “${status}”:`) || '';
  const key = $('#admin-key').value || undefined;
  try {
    await api('/api/admin/account-status', { method: 'POST', adminKey: key, body: { account_id: accountId, status, note } });
    setMessage($('#admin-message'), `Account status changed to ${status}.`, 'success');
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
  } catch (error) { setMessage($('#auth-message'), `Could not connect to the local service: ${error.message}`, 'error'); }
})();

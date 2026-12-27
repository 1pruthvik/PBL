const $ = (selector) => document.querySelector(selector);
const state = { models: [], user: null };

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
  const status = user.status;
  const statusText = status === 'active'
    ? 'Account active. This demo does not verify real-world identity.'
    : status === 'review'
      ? `Temporary review hold: ${user.review_reason || 'activity needs a human check'}. This may be a false alarm.`
      : `Access suspended: ${user.review_reason || 'contact the project operator for review'}.`;
  $('#account-state').textContent = statusText;
  const review = $('#review-status');
  review.textContent = statusText;
  review.className = `status-box ${status}`;
  const disabled = status !== 'active';
  $('#predict-button').disabled = disabled;
  $('#model-select').disabled = disabled;
  renderEvents();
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
    option.textContent = `${model.name} · ${model.task}`;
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
  const features = [...$('#feature-fields').querySelectorAll('input')].map(input => Number(input.value));
  $('#predict-button').disabled = true;
  $('#prediction-result').hidden = true;
  setMessage($('#predict-message'), 'Running the demo model…');
  try {
    const data = await api('/api/account/predict', { method: 'POST', body: { model_id: model.id, features } });
    $('#prediction-result').textContent = JSON.stringify(data.prediction, null, 2);
    $('#prediction-result').hidden = false;
    setMessage($('#predict-message'), `${data.queries_remaining} demo requests remain in the rolling 24-hour allowance. ${data.monitoring_note}`, 'success');
    await refreshMe();
  } catch (error) {
    setMessage($('#predict-message'), error.message, 'error');
    if (error.data?.account_status) await refreshMe();
  } finally { $('#predict-button').disabled = state.user?.status !== 'active'; }
});

$('#load-review').addEventListener('click', loadAdmin);
async function loadAdmin() {
  const key = $('#admin-key').value;
  setMessage($('#admin-message'), 'Loading accounts…');
  try {
    const data = await api('/api/admin/accounts', { adminKey: key });
    const holder = $('#admin-list'); holder.replaceChildren();
    for (const account of data.accounts) {
      const row = document.createElement('div'); row.className = 'admin-row';
      const info = document.createElement('div');
      const title = document.createElement('strong'); title.textContent = `${account.name} · ${account.email}`;
      const meta = document.createElement('small'); meta.textContent = `${account.status}${account.review_reason ? ` — ${account.review_reason}` : ''}`;
      info.append(title, meta);
      const actions = document.createElement('div'); actions.className = 'admin-actions';
      for (const [status, label] of [['active', 'Restore access'], ['review', 'Keep in review'], ['suspended', 'Suspend']]) {
        const button = document.createElement('button'); button.className = 'button secondary'; button.type = 'button'; button.textContent = label;
        button.addEventListener('click', () => changeAccountStatus(account.id, status));
        actions.append(button);
      }
      row.append(info, actions); holder.append(row);
    }
    setMessage($('#admin-message'), `Loaded ${data.accounts.length} account(s). Review flags are not proof of misuse.`, 'success');
  } catch (error) { setMessage($('#admin-message'), error.message, 'error'); }
}

async function changeAccountStatus(accountId, status) {
  const note = window.prompt(`Optional reason for setting this account to “${status}”:`) || '';
  try {
    await api('/api/admin/account-status', { method: 'POST', adminKey: $('#admin-key').value, body: { account_id: accountId, status, note } });
    setMessage($('#admin-message'), `Account status changed to ${status}.`, 'success');
    await loadAdmin();
    await refreshMe();
  } catch (error) { setMessage($('#admin-message'), error.message, 'error'); }
}

(async function init() {
  try {
    const [models] = await Promise.all([api('/api/account/models'), refreshMe()]);
    state.models = models.models;
    renderModels();
    if (state.user) updateAccount(state.user);
  } catch (error) { setMessage($('#auth-message'), `Could not connect to the local service: ${error.message}`, 'error'); }
})();

(() => {
  const runButton = document.getElementById('build-surrogate');
  const status = document.getElementById('surrogate-status');
  const errorNode = document.getElementById('surrogate-error');
  const output = document.getElementById('surrogate-output');
  const offButton = document.getElementById('surrogate-mode-off');
  const onButton = document.getElementById('surrogate-mode-on');
  const weightBody = document.getElementById('surrogate-weights');
  const pairBody = document.getElementById('surrogate-pair-rows');
  let latest = null;
  let selectedMode = 'off';
  let busy = false;

  const setText = (id, value) => {
    const node = document.getElementById(id);
    if (node) node.textContent = value;
  };
  const pct = (value) => Number.isFinite(value) ? `${value.toFixed(1)}%` : 'Not measured';
  const valueText = (value) => Number.isFinite(value) ? value.toFixed(6) : 'Not available';
  const labelText = (label) => label === 1 ? 'Pass (1)' : (label === 0 ? 'Not pass (0)' : '—');

  function equationFor(model, featureNames) {
    if (!Number.isFinite(model.intercept)) return 'Equation unavailable for this run.';
    const terms = featureNames.map((name) => {
      const coefficient = model.coefficients?.[name];
      if (!Number.isFinite(coefficient)) return null;
      const sign = coefficient < 0 ? ' − ' : ' + ';
      return `${sign}${Math.abs(coefficient).toFixed(4)} × ${name}`;
    }).filter(Boolean);
    const bias = `P(pass) = sigmoid(${model.intercept.toFixed(4)}${terms.join('')})`;
    return `${bias}; predict pass when P(pass) ≥ 0.5.`;
  }

  function renderWeights(model, featureNames) {
    if (!weightBody) return;
    const fragment = document.createDocumentFragment();
    const rows = [['Intercept (bias)', model.intercept], ...featureNames.map((name) => [name, model.coefficients?.[name]])];
    rows.forEach(([name, value]) => {
      const tr = document.createElement('tr');
      const nameCell = document.createElement('th');
      nameCell.scope = 'row';
      nameCell.textContent = name;
      const valueCell = document.createElement('td');
      valueCell.textContent = valueText(value);
      tr.append(nameCell, valueCell);
      fragment.appendChild(tr);
    });
    weightBody.replaceChildren(fragment);
  }

  function renderPairs(run, featureNames) {
    if (!pairBody) return;
    const queryLog = Array.isArray(run.query_log) ? run.query_log : [];
    const answered = queryLog.filter((item) => item.status === 'answered');
    const fragment = document.createDocumentFragment();
    answered.forEach((item) => {
      const tr = document.createElement('tr');
      const values = [item.request_number, ...featureNames.map((feature) => item.input?.[feature]), labelText(item.label)];
      values.forEach((value, index) => {
        const cell = document.createElement(index === 0 || index === values.length - 1 ? 'th' : 'td');
        if (index === 0) cell.scope = 'row';
        if (index > 0 && index <= featureNames.length && typeof value === 'number') cell.textContent = value.toFixed(4);
        else cell.textContent = value === undefined || value === null ? '—' : String(value);
        tr.appendChild(cell);
      });
      fragment.appendChild(tr);
    });
    pairBody.replaceChildren(fragment);
    const blocked = queryLog.filter((item) => item.status === 'blocked_before_prediction').length;
    setText('pairs-description', `${answered.length} actual teacher input/label pairs were used to fit this surrogate. Values are normalized to the teacher training-partition min/max range.`);
    setText('blocked-pair-note', blocked
      ? `${blocked} additional candidate input(s) were blocked before a teacher label was returned, so they were not training pairs.`
      : 'No candidate inputs were blocked in this run.');
  }

  function renderMode(mode) {
    if (!latest || !['on', 'off'].includes(mode)) return;
    selectedMode = mode;
    const run = latest[`protection_${mode}`];
    const model = run?.surrogate_model;
    const names = Array.isArray(run?.feature_names) ? run.feature_names : [];
    if (!run || !model || !Array.isArray(run.query_log)) {
      status.textContent = 'The server did not return enough actual model data to show this training run.';
      return;
    }
    offButton?.setAttribute('aria-pressed', String(mode === 'off'));
    onButton?.setAttribute('aria-pressed', String(mode === 'on'));
    const pairs = run.query_log.filter((item) => item.status === 'answered').length;
    setText('stage-queries', String(run.requests_observed));
    setText('stage-pairs', String(pairs));
    setText('stage-fit', `${model.family} fitted`);
    setText('stage-evaluate', `${pct(run.surrogate_accuracy_pct)} accuracy`);
    setText('teacher-accuracy', pct(run.original_model_accuracy_pct));
    setText('surrogate-accuracy', pct(run.surrogate_accuracy_pct));
    setText('surrogate-agreement', pct(run.copy_agreement_pct));
    setText('training-pair-count', String(model.training_examples));
    setText('surrogate-fit-description', `${model.family}; trained using ${model.training_signal} from the local sandbox. Fitting used ${model.fit_algorithm}, ${model.fit_steps} steps, learning rate ${model.learning_rate}, and L2 regularization ${model.l2_regularization}.`);
    setText('surrogate-equation', equationFor(model, names));
    setText('pairs-description', '');
    renderWeights(model, names);
    renderPairs(run, names);
    const blocked = run.query_log.filter((item) => item.status === 'blocked_before_prediction').length;
    status.textContent = `${mode === 'off' ? 'Protection off' : 'Protection on'}: ${run.queries_answered} answers returned from ${run.requests_observed} observed requests; ${model.training_examples} answer pairs trained the surrogate${blocked ? `; ${blocked} candidate was blocked before prediction` : ''}.`;
  }

  async function buildSurrogate() {
    if (busy) return;
    busy = true;
    runButton.disabled = true;
    output.hidden = true;
    errorNode.hidden = true;
    status.textContent = 'Running the real local extraction experiment in fresh protected and unprotected sandboxes. Waiting for the actual query pairs and fitted coefficients…';
    try {
      const response = await fetch('/api/demo/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scenario: 'extraction' }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.error === 'string' ? data.error : 'The local training run did not finish.');
      if (!data.demo_only || !data.protection_on || !data.protection_off) throw new Error('The server returned an incomplete training run.');
      latest = data;
      output.hidden = false;
      renderMode(selectedMode);
      output.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
    } catch (error) {
      errorNode.textContent = error.message || 'The local model could not be trained.';
      errorNode.hidden = false;
      status.textContent = 'The run failed; no surrogate result is shown.';
    } finally {
      busy = false;
      runButton.disabled = false;
    }
  }

  runButton?.addEventListener('click', buildSurrogate);
  offButton?.addEventListener('click', () => renderMode('off'));
  onButton?.addEventListener('click', () => renderMode('on'));
})();

(() => {
  const panels = [
    document.getElementById('step-model'),
    document.getElementById('step-asker'),
    document.getElementById('step-run'),
    document.getElementById('step-result'),
  ];
  const steps = [...document.querySelectorAll('.copy-stepper li')];
  const stepCount = document.getElementById('step-count');
  const scenarioButtons = [...document.querySelectorAll('[data-scenario]')];
  const runButton = document.getElementById('run-copy-test');
  const protectionSwitch = document.getElementById('protection-switch');
  const progress = document.getElementById('demo-progress');
  const progressBar = document.getElementById('run-progress');
  const flow = document.getElementById('copy-flow');
  const traceStatus = document.getElementById('trace-status');
  const traceMode = document.getElementById('trace-mode');
  const traceTable = document.getElementById('trace-table-wrap');
  const traceBody = document.getElementById('trace-table-body');
  const traceSummary = document.getElementById('trace-summary');
  const traceOnButton = document.getElementById('trace-on');
  const traceOffButton = document.getElementById('trace-off');
  const downloadTraceButton = document.getElementById('download-trace');
  const showResultsButton = document.getElementById('show-demo-results');
  let currentTraceData = null;
  let currentTraceMode = 'on';
  let currentStep = 0;
  let scenario = 'honest';
  let latestResult = null;
  let busy = false;
  let copyDemoAvailable = false;

  const panelsByStep = [
    ['step-model', 'step-next-1'],
    ['step-asker', 'step-back-2', 'step-next-2'],
    ['step-run', 'step-back-3', 'run-copy-test'],
    ['step-result', 'step-back-4', 'run-again'],
  ];
  const setText = (id, text) => {
    const node = document.getElementById(id);
    if (node) node.textContent = text;
  };
  const numberOrNull = (value) => typeof value === 'number' && Number.isFinite(value) ? value : null;
  const displayPercent = (value) => {
    const n = numberOrNull(value);
    return n === null ? 'Not measured' : `${n.toFixed(1)}%`;
  };

  function showStep(next) {
    currentStep = Math.max(0, Math.min(3, next));
    panels.forEach((panel, index) => { if (panel) panel.hidden = index !== currentStep; });
    steps.forEach((item, index) => {
      if (index === currentStep) item.setAttribute('aria-current', 'step');
      else item.removeAttribute('aria-current');
    });
    if (stepCount) stepCount.textContent = `Step ${currentStep + 1} of 4`;
    const heading = panels[currentStep]?.querySelector('h2');
    if (heading) { heading.setAttribute('tabindex', '-1'); heading.focus({ preventScroll: true }); }
    window.scrollTo({ top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  }

  function showModelMetrics(health) {
    const metrics = health?.demo_model_metrics;
    const accuracy = numberOrNull(metrics?.accuracy_pct);
    const baseline = numberOrNull(metrics?.majority_baseline_accuracy_pct);
    const balanced = numberOrNull(metrics?.balanced_accuracy_pct);
    const macroF1 = numberOrNull(metrics?.macro_f1_pct);
    const rows = Number.isInteger(metrics?.holdout_rows) && metrics.holdout_rows > 0 ? metrics.holdout_rows : null;
    if (accuracy === null || baseline === null || balanced === null || macroF1 === null || rows === null) {
      throw new Error('The server did not provide complete model results. No scores are shown.');
    }
    setText('model-accuracy', `${accuracy.toFixed(1)}%`);
    setText('baseline-accuracy', `${baseline.toFixed(1)}%`);
    setText('model-comparison-note', accuracy >= baseline
      ? `On ${rows} held-out student records, this model matched or exceeded the always-guess-pass accuracy. That is one small study, not a promise about future students.`
      : `On ${rows} held-out student records, this model scored below always guessing “pass.” The accuracy figure alone is not a reason to rely on this model.`);
    setText('balanced-score-note', `Balanced accuracy was ${balanced.toFixed(1)}% and macro-F1 was ${macroF1.toFixed(1)}%. These scores give the smaller class more weight; they are also measured on this small held-out group.`);
    setText('dataset-note', 'The example uses UCI Student Performance student records. Final grades G1 and G2 are excluded. The held-out group is small and has more passing than failing students.');
    document.getElementById('metrics-loading').hidden = true;
    document.getElementById('model-metrics').hidden = false;
    copyDemoAvailable = health.copy_demo_guard_active === true;
    if (!copyDemoAvailable) {
      setText('metrics-error', 'The isolated demo guard is off, so the protection-on comparison cannot run. The server must confirm calibration before showing protected results.');
      document.getElementById('metrics-error').hidden = false;
      if (runButton) runButton.disabled = true;
    }
  }

  async function loadMetrics() {
    try {
      const response = await fetch('/api/health', { cache: 'no-store' });
      if (!response.ok) throw new Error('The server could not provide the demo status.');
      showModelMetrics(await response.json());
    } catch (error) {
      document.getElementById('metrics-loading').hidden = true;
      setText('metrics-error', error.message || 'The server is offline. Scores are unavailable.');
      document.getElementById('metrics-error').hidden = false;
      copyDemoAvailable = false;
      if (runButton) runButton.disabled = true;
    }
  }

  function selectScenario(button) {
    scenario = button.dataset.scenario;
    scenarioButtons.forEach((option) => option.setAttribute('aria-pressed', String(option === button)));
  }

  function resetTracePanel() {
    currentTraceData = null;
    if (traceStatus) {
      const names = {
        honest: 'A few natural-use inputs',
        random: 'Broad random inputs',
        careful: 'Low-rate natural-style inputs',
        extraction: 'Systematic extraction-style inputs',
      };
      traceStatus.textContent = `${names[scenario] || 'Selected pattern'} — run the test to show the exact local model inputs and answers for both settings.`;
    }
    if (traceMode) traceMode.hidden = true;
    if (traceSummary) traceSummary.hidden = true;
    if (traceTable) traceTable.hidden = true;
    if (traceBody) traceBody.replaceChildren();
    if (downloadTraceButton) downloadTraceButton.hidden = true;
    if (showResultsButton) showResultsButton.hidden = true;
  }

  function renderTraceMode(mode) {
    if (!currentTraceData || !['on', 'off'].includes(mode)) return;
    currentTraceMode = mode;
    const run = currentTraceData[`protection_${mode}`];
    const rows = Array.isArray(run?.query_log) ? run.query_log : null;
    if (!rows || !Array.isArray(run.feature_names)) {
      if (traceStatus) traceStatus.textContent = 'The server did not return the request inputs, so no trace is displayed.';
      if (traceTable) traceTable.hidden = true;
      if (downloadTraceButton) downloadTraceButton.hidden = true;
      return;
    }
    traceOnButton?.setAttribute('aria-pressed', String(mode === 'on'));
    traceOffButton?.setAttribute('aria-pressed', String(mode === 'off'));
    const modeLabel = mode === 'on' ? 'Protection on' : 'Protection off';
    if (traceStatus) traceStatus.textContent = `${modeLabel}: showing every candidate input observed by the local research sandbox. Allowed inputs were evaluated by the teacher; a blocked input was not passed to it. Feature values are min-max normalized. This is a local simulation, not external HTTP traffic.`;
    const signalRows = rows.filter((item) => item.monitor_alert).length;
    if (traceSummary) {
      traceSummary.hidden = false;
      const policyNote = mode === 'off'
        ? `Detection/blocking disabled; ${signalRows} request(s) had monitor signals, but they were not enforced.`
        : (run.stopped ? `Monitor blocked request ${run.detection_delay}.` : `${signalRows} request(s) had monitor signals.`);
      traceSummary.textContent = `${run.requests_observed} observed • ${run.queries_answered} answered • ${rows.length} inputs shown. ${policyNote}`;
    }
    if (traceBody) {
      const fragment = document.createDocumentFragment();
      rows.forEach((item) => {
        const tr = document.createElement('tr');
        const values = [item.request_number];
        run.feature_names.forEach((name) => values.push(item.input?.[name]));
        const isBlocked = item.status === 'blocked_before_prediction';
        values.push(isBlocked ? 'Blocked; no answer' : (item.label === 1 ? 'Pass' : (item.label === 0 ? 'Not pass' : 'No label')));
        const signals = Array.isArray(item.monitor_signals) ? item.monitor_signals : [];
        values.push(isBlocked ? 'Blocked' : (signals.length
          ? (mode === 'off' ? `Signal, not enforced: ${signals.join(', ')}` : `Signal: ${signals.join(', ')}`)
          : 'No signal'));
        values.forEach((value, index) => {
          const td = document.createElement('td');
          if (index > 0 && index <= run.feature_names.length && typeof value === 'number') td.textContent = value.toFixed(4);
          else td.textContent = value === undefined || value === null ? '—' : String(value);
          tr.appendChild(td);
        });
        fragment.appendChild(tr);
      });
      traceBody.replaceChildren(fragment);
    }
    if (traceTable) traceTable.hidden = rows.length === 0;
    if (downloadTraceButton) downloadTraceButton.hidden = rows.length === 0;
  }

  function renderRequestTrace(data) {
    currentTraceData = data;
    currentTraceMode = 'on';
    if (traceMode) traceMode.hidden = false;
    if (showResultsButton) showResultsButton.hidden = false;
    renderTraceMode(currentTraceMode);
  }

  function downloadCurrentTrace() {
    const run = currentTraceData?.[`protection_${currentTraceMode}`];
    const rows = Array.isArray(run?.query_log) ? run.query_log : [];
    if (!rows.length) return;
    const columns = ['request_number', ...(run.feature_names || []), 'status', 'label', 'monitor_alert', 'monitor_signals'];
    const escape = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`;
    const lines = [columns.map(escape).join(',')];
    rows.forEach((item) => {
      lines.push([
        item.request_number,
        ...(run.feature_names || []).map((name) => item.input?.[name]),
        item.status,
        item.label,
        item.monitor_alert,
        (item.monitor_signals || []).join('; '),
      ].map(escape).join(','));
    });
    const blob = new Blob([lines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `modelguard-${scenario}-protection-${currentTraceMode}-trace.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  function sentenceFor(run, protectionOn) {
    const count = Number.isInteger(run?.queries_answered) ? run.queries_answered : null;
    if (count === null) return 'The server did not return a usable result. No outcome is reported.';
    if (scenario === 'honest') {
      return run.stopped
        ? `The honest-use example was paused after ${count} answers. Honest people can be stopped by mistake.`
        : `The honest-use example was not stopped. It received ${count} answers; no copying score is measured for this short ordinary-use example.`;
    }
    if (scenario === 'extraction') {
      const observed = Number.isInteger(run?.requests_observed) ? run.requests_observed : count;
      if (!protectionOn) return `With protection off, the extraction-style test received ${count} model answers.`;
      return run.stopped
        ? `The calibrated monitor blocked this systematic extraction-style pattern after observing ${observed} requests; the model answered ${count}. A signal is not proof of a person's intent.`
        : `The calibrated monitor did not block this extraction-style pattern. It received ${count} model answers; this test cannot guarantee every attempt will be caught.`;
    }
    if (!protectionOn) return `With protection off, the test kept answering and returned ${count} answers.`;
    return run.stopped
      ? `The calibrated check stopped this question pattern after ${count} answers. This is a risk signal, not proof of misuse.`
      : `The calibrated check did not stop this question pattern. It returned ${count} answers; careful questions can get through.`;
  }

  function setBar(id, count, max) {
    const bar = document.getElementById(id);
    if (!bar) return;
    const value = Number.isInteger(count) && count >= 0 ? count : null;
    bar.style.width = value === null || max <= 0 ? '0%' : `${Math.max(0, Math.min(100, value / max * 100))}%`;
  }

  function renderResult(data) {
    const protectedRun = data?.protection_on;
    const unprotectedRun = data?.protection_off;
    if (!data?.demo_only || !protectedRun || !unprotectedRun) throw new Error('The demo result was incomplete. No scores are shown.');
    latestResult = data;
    const protectionOn = Boolean(protectionSwitch?.checked);
    const selected = protectionOn ? protectedRun : unprotectedRun;
    if (!selected || !Number.isInteger(selected.queries_answered)) throw new Error('The selected test did not return a valid question count.');
    setText('result-headline', sentenceFor(selected, protectionOn));
    setText('result-answered', String(selected.queries_answered));
    setText('result-original-accuracy', displayPercent(selected.original_model_accuracy_pct));
    setText('result-surrogate-accuracy', displayPercent(selected.surrogate_accuracy_pct));
    setText('result-agreement', displayPercent(selected.copy_agreement_pct));
    setText('result-trained-from-api', selected.surrogate_training_source === 'local model API responses only' ? 'Yes — local API responses only' : 'Not reported');
    setText('result-stopped', selected.stopped ? 'Yes, paused' : 'No');
    setText('count-on', `${protectedRun.queries_answered} answered`);
    setText('count-off', `${unprotectedRun.queries_answered} answered`);
    const max = Math.max(1, protectedRun.queries_answered, unprotectedRun.queries_answered);
    setBar('bar-on', protectedRun.queries_answered, max);
    setBar('bar-off', unprotectedRun.queries_answered, max);
    const extra = scenario === 'honest'
      ? 'This is an ordinary-use example; agreement with a trained copy is not measured.'
      : `With protection ${protectedRun.stopped ? 'on, the test stopped after ' + protectedRun.queries_answered : 'on, ' + protectedRun.queries_answered + ' answers were returned'}; with it off, ${unprotectedRun.queries_answered} answers were returned.`;
    setText('comparison-explanation', extra);
    setText('study-limits', data.disclaimer || 'This small local test cannot prove that copying is impossible or predict results for other models or people.');
    progress.dataset.state = 'complete';
    progress.textContent = `Answered ${selected.queries_answered}${selected.stopped ? ', then stopped.' : ' questions; the test did not stop.'}`;
    if (progressBar) progressBar.value = 1;
    flow?.classList.remove('is-running', 'is-stopped', 'is-passed');
    flow?.classList.add(selected.stopped ? 'is-stopped' : 'is-passed');
  }

  async function runTest() {
    if (busy || !copyDemoAvailable) return;
    busy = true;
    runButton.disabled = true;
    progress.dataset.state = 'running';
    progress.textContent = 'The local server is running both isolated examples…';
    if (traceStatus) traceStatus.textContent = 'Running the selected pattern in two fresh sandbox sessions. The complete inputs and outcomes will appear here when both runs finish.';
    if (progressBar) progressBar.removeAttribute('value');
    flow?.classList.remove('is-stopped', 'is-passed');
    flow?.classList.add('is-running');
    try {
      const response = await fetch('/api/demo/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scenario }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.error === 'string' ? data.error : 'The local test could not finish.');
      renderResult(data);
      renderRequestTrace(data);
      progress.textContent = 'Both isolated runs finished. Inspect the complete request inputs on the right, then continue to the result summary.';
    } catch (error) {
      flow?.classList.remove('is-running', 'is-stopped', 'is-passed');
      progress.dataset.state = 'error';
      progress.textContent = `Run failed: ${error.message || 'The local server did not return a result.'}`;
      if (progressBar) { progressBar.removeAttribute('indeterminate'); progressBar.value = 0; }
    } finally {
      busy = false;
      runButton.disabled = !copyDemoAvailable;
    }
  }

  document.getElementById('step-next-1')?.addEventListener('click', () => showStep(1));
  document.getElementById('step-back-2')?.addEventListener('click', () => showStep(0));
  document.getElementById('step-next-2')?.addEventListener('click', () => { resetTracePanel(); showStep(2); });
  document.getElementById('step-back-3')?.addEventListener('click', () => showStep(1));
  document.getElementById('step-back-4')?.addEventListener('click', () => showStep(2));
  document.getElementById('run-again')?.addEventListener('click', () => showStep(1));
  scenarioButtons.forEach((button) => button.addEventListener('click', () => selectScenario(button)));
  runButton?.addEventListener('click', runTest);
  traceOnButton?.addEventListener('click', () => renderTraceMode('on'));
  traceOffButton?.addEventListener('click', () => renderTraceMode('off'));
  downloadTraceButton?.addEventListener('click', downloadCurrentTrace);
  showResultsButton?.addEventListener('click', () => showStep(3));
  protectionSwitch?.addEventListener('change', () => {
    if (latestResult) renderResult(latestResult);
  });
  loadMetrics();
})();

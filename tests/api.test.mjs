import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';

const port = 3301;
const base = `http://127.0.0.1:${port}`;
let server;
before(async () => {
  server = spawn(process.execPath, ['backend/dist/main.js'], { env: { ...process.env, PORT: String(port) }, stdio: 'ignore' });
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    try { const response = await fetch(`${base}/health`); if (response.ok) return; } catch {}
    await new Promise(resolve => setTimeout(resolve, 150));
  }
  throw new Error('Nest API did not start within 15 seconds');
});
after(() => server?.kill('SIGTERM'));

test('serves health and all three home presets', async () => {
  const health = await (await fetch(`${base}/health`)).json();
  assert.equal(health.status, 'ok');
  const layouts = await (await fetch(`${base}/api/layouts`)).json();
  assert.deepEqual(layouts.map(item => item.id), ['1bhk', '2bhk', 'duplex']);
  assert.equal(layouts.find(item => item.id === 'duplex').floors, 2);
});
test('returns a material-aware coverage grid and named spot strength', async () => {
  const layout = '1bhk';
  const response = await fetch(`${base}/api/simulate`, { method: 'POST', headers: {'content-type':'application/json'}, body: JSON.stringify({ layout, router:{x:4.3,z:3.4,floor:0}, pins:[{id:'desk',label:'Desk',kind:'work',x:2,z:6,floor:0}], frequency:5 }) });
  const result = await response.json();
  assert.ok(result.grid.length > 100);
  assert.ok(result.coverage >= 0 && result.coverage <= 100);
  assert.equal(result.pinResults[0].id, 'desk');
  assert.ok(result.pinResults[0].rssi >= -96 && result.pinResults[0].rssi <= -30);
});
test('optimizer proposes an in-home location and reports its predicted improvement', async () => {
  const response = await fetch(`${base}/api/optimize`, { method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({layout:'2bhk',frequency:5,pins:[{id:'office',label:'Office',kind:'work',x:2,z:7,floor:0},{id:'tv',label:'TV',kind:'tv',x:4,z:2,floor:0}]}) });
  const result = await response.json();
  assert.ok(result.point.x >= 0 && result.point.x <= 12);
  assert.ok(result.point.z >= 0 && result.point.z <= 9);
  assert.equal(result.point.floor, 0);
  assert.ok(Number.isFinite(result.gain));
});
test('stores a plan and exposes Prometheus text metrics', async () => {
  await fetch(`${base}/api/plans/test`, { method:'PUT',headers:{'content-type':'application/json'},body:JSON.stringify({layout:'1bhk',router:{x:2,z:2,floor:0}}) });
  const saved = await (await fetch(`${base}/api/plans/test`)).json();
  assert.equal(saved.layout,'1bhk');
  const metricsResponse = await fetch(`${base}/metrics`);
  assert.match(metricsResponse.headers.get('content-type'),/text\/plain/);
  const metrics=await metricsResponse.text();
  assert.match(metrics,/wifi_yahan_simulations_total/);
  assert.match(metrics,/wifi_yahan_recommendations_total/);
});
test('Power Automate is safely optional when no webhook is configured', async () => {
  const response = await fetch(`${base}/api/workflow/recommendation`, {method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({event:'test'})});
  const result=await response.json();
  assert.equal(response.status,202);
  assert.equal(result.configured,false);
});

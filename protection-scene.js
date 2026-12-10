import * as THREE from 'three';

const canvas = document.querySelector('#protection-scene');
const fallbackBox = document.querySelector('#webgl-fallback');
const toggleMotionBtn = document.querySelector('#toggle-motion');
const reducedMotionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
let userPaused = false;
let prefersReduced = reducedMotionQuery.matches;

function motionAllowed() {
  return !prefersReduced && !userPaused;
}

function updateMotionButton() {
  if (!toggleMotionBtn) return;
  const paused = !motionAllowed();
  toggleMotionBtn.setAttribute('aria-pressed', String(paused));
  toggleMotionBtn.textContent = prefersReduced
    ? 'REDUCED MOTION ACTIVE'
    : userPaused
    ? 'RESUME 3D MOTION'
    : 'PAUSE 3D MOTION';
}

let renderer = null;
let scene = null;
let camera = null;
let gateway = null;
let attacker = null;
let model = null;
let shield = null;
let shieldWire = null;
let sparks = [];
let floaters = [];
let packets = [];
let inCurve = null;
let outCurve = null;
let returnCurve = null;
let flowMats = null;
let running = false;
let pressure = 1;
let active = false;

function initScene() {
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  } catch {
    renderer = null;
  }
  if (!renderer) {
    if (canvas) canvas.hidden = true;
    if (fallbackBox) fallbackBox.hidden = false;
    if (toggleMotionBtn) toggleMotionBtn.hidden = true;
    return;
  }

  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  scene = new THREE.Scene();
  scene.fog = new THREE.Fog(0xf5f7fc, 12, 25);
  camera = new THREE.PerspectiveCamera(37, 1, 0.1, 80);
  camera.position.set(0, 5.5, 13.7);
  camera.lookAt(0, 0.7, 0);

  scene.add(new THREE.HemisphereLight(0xffffff, 0xc5cce5, 2.1));
  const key = new THREE.DirectionalLight(0xffffff, 2.4);
  key.position.set(-4, 8, 7);
  scene.add(key);
  const rim = new THREE.PointLight(0x7b82ed, 65, 12);
  rim.position.set(2, 3, 1);
  scene.add(rim);

  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(30, 20),
    new THREE.MeshStandardMaterial({ color: 0xf4f6fb, roughness: 0.94 })
  );
  ground.rotation.x = -Math.PI / 2;
  ground.position.y = -0.14;
  scene.add(ground);

  const grid = new THREE.GridHelper(24, 24, 0xd7ddec, 0xe6eaf2);
  grid.position.y = -0.125;
  scene.add(grid);

  const mat = (color, roughness = 0.4, metalness = 0.05, emissive = 0) =>
    new THREE.MeshStandardMaterial({ color, roughness, metalness, emissive, emissiveIntensity: 0.16 });

  function label(text, color = '#47556e') {
    const c = document.createElement('canvas');
    c.width = 512;
    c.height = 128;
    const x = c.getContext('2d');
    x.clearRect(0, 0, 512, 128);
    x.fillStyle = 'rgba(255,255,255,.94)';
    x.strokeStyle = 'rgba(224,229,240,.95)';
    x.lineWidth = 3;
    x.beginPath();
    x.roundRect(8, 12, 496, 104, 24);
    x.fill();
    x.stroke();
    x.fillStyle = color;
    x.font = '700 29px Arial';
    x.textAlign = 'center';
    x.textBaseline = 'middle';
    x.fillText(text.toUpperCase(), 256, 65);
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace;
    const m = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, transparent: true, depthWrite: false }));
    m.scale.set(2.7, 0.68, 1);
    return m;
  }

  function station(x, z, color, title, kind) {
    const g = new THREE.Group();
    g.position.set(x, 0, z);
    scene.add(g);
    const plinth = new THREE.Mesh(new THREE.CylinderGeometry(0.79, 0.9, 0.22, 48), mat(0xffffff, 0.32, 0.12));
    plinth.position.y = 0.04;
    g.add(plinth);
    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(0.77, 0.025, 8, 72),
      new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.75 })
    );
    ring.rotation.x = Math.PI / 2;
    ring.position.y = 0.17;
    g.add(ring);
    let obj;
    if (kind === 'person') {
      obj = new THREE.Group();
      const head = new THREE.Mesh(new THREE.SphereGeometry(0.21, 24, 18), mat(0xf4c68b));
      head.position.y = 1.18;
      obj.add(head);
      const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.27, 0.53, 8, 18), mat(color, 0.32, 0.04));
      body.position.y = 0.67;
      obj.add(body);
      const laptop = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.28, 0.06), mat(0x64728b));
      laptop.position.set(0, 0.77, 0.29);
      obj.add(laptop);
    } else if (kind === 'shield') {
      obj = new THREE.Group();
      const orb = new THREE.Mesh(
        new THREE.OctahedronGeometry(0.5, 1),
        new THREE.MeshStandardMaterial({
          color,
          metalness: 0.2,
          roughness: 0.22,
          emissive: color,
          emissiveIntensity: 0.25,
          transparent: true,
          opacity: 0.95,
        })
      );
      obj.add(orb);
      const inner = new THREE.Mesh(
        new THREE.IcosahedronGeometry(0.28, 1),
        new THREE.MeshStandardMaterial({ color: 0xffffff, metalness: 0.1, roughness: 0.2, emissive: color, emissiveIntensity: 0.38 })
      );
      obj.add(inner);
    } else {
      obj = new THREE.Group();
      const core = new THREE.Mesh(
        new THREE.SphereGeometry(0.42, 32, 24),
        new THREE.MeshStandardMaterial({ color, roughness: 0.26, metalness: 0.18, emissive: color, emissiveIntensity: 0.12 })
      );
      obj.add(core);
      for (let i = 0; i < 3; i++) {
        const tor = new THREE.Mesh(
          new THREE.TorusGeometry(0.55 + i * 0.12, 0.018, 8, 64),
          new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.58 - i * 0.1 })
        );
        tor.rotation.set(i * 0.56, i * 0.7, 0);
        obj.add(tor);
      }
    }
    obj.position.y = kind === 'person' ? 0 : 0.92;
    g.add(obj);
    const text = label(title, kind === 'shield' ? '#5b63c8' : '#47556e');
    text.position.set(0, 2.15, 0);
    g.add(text);
    return { group: g, object: obj, color };
  }

  attacker = station(-4, 0, 0xe2a14d, 'API Client', 'person');
  gateway = station(-1.25, 0, 0x7378df, 'Policy Gate', 'shield');
  model = station(2.55, 0, 0x3ba982, 'Active Model', 'model');

  shield = new THREE.Mesh(
    new THREE.SphereGeometry(1.52, 48, 40),
    new THREE.MeshPhysicalMaterial({
      color: 0x777ee9,
      transparent: true,
      opacity: 0.075,
      roughness: 0.18,
      metalness: 0.04,
      side: THREE.DoubleSide,
      depthWrite: false,
    })
  );
  shield.position.set(-1.25, 1.0, 0);
  scene.add(shield);

  shieldWire = new THREE.Mesh(
    new THREE.SphereGeometry(1.55, 24, 16),
    new THREE.MeshBasicMaterial({ color: 0x8589e7, wireframe: true, transparent: true, opacity: 0.15 })
  );
  shieldWire.position.copy(shield.position);
  scene.add(shieldWire);

  flowMats = {
    attack: new THREE.MeshBasicMaterial({ color: 0xe7a24c }),
    guard: new THREE.MeshBasicMaterial({ color: 0x7479dc }),
    safe: new THREE.MeshBasicMaterial({ color: 0x43b486 }),
  };

  function makePath(points, color) {
    const curve = new THREE.CatmullRomCurve3(points.map((p) => new THREE.Vector3(...p)));
    const mesh = new THREE.Mesh(
      new THREE.TubeGeometry(curve, 70, 0.018, 7, false),
      new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.47 })
    );
    scene.add(mesh);
    return curve;
  }

  inCurve = makePath([[-3.15, 0.82, 0], [-2.5, 0.84, 0.1], [-1.3, 0.82, 0.15]], 0xe6ad66);
  outCurve = makePath([[-0.5, 0.9, 0], [0.5, 0.92, 0], [1.65, 0.88, 0]], 0x65b99a);
  returnCurve = makePath([[1.65, 0.53, 0.1], [0.5, 0.48, 0.1], [-0.5, 0.54, 0.1]], 0xa7cbbd);

  packets = [];
  for (let i = 0; i < 8; i++) {
    const mesh = new THREE.Mesh(
      new THREE.SphereGeometry(i % 3 === 0 ? 0.075 : 0.052, 12, 10),
      i % 3 === 0 ? flowMats.attack : flowMats.safe
    );
    scene.add(mesh);
    packets.push({ mesh, offset: i / 8, route: i % 4 === 0 ? 'in' : i % 4 === 1 ? 'out' : 'back', speed: 0.055 + (i % 3) * 0.016 });
  }

  sparks = [];
  for (let i = 0; i < 24; i++) {
    const m = new THREE.Mesh(
      new THREE.SphereGeometry(0.026, 8, 8),
      new THREE.MeshBasicMaterial({ color: i % 2 ? 0x8889e8 : 0xe9ad5e, transparent: true, opacity: 0.55 })
    );
    const a = i * 2.399;
    const r = 1.12 + (i % 5) * 0.07;
    m.position.set(-1.25 + Math.cos(a) * r, 0.95 + Math.sin(a * 1.4) * 0.9, Math.sin(a) * r);
    scene.add(m);
    sparks.push(m);
  }

  floaters = [];
  for (let i = 0; i < 22; i++) {
    const m = new THREE.Mesh(
      new THREE.SphereGeometry(0.018 + (i % 4) * 0.006, 7, 7),
      new THREE.MeshBasicMaterial({ color: i % 2 ? 0x9fa9d9 : 0xbac7dc, transparent: true, opacity: 0.58 })
    );
    m.position.set((Math.random() - 0.5) * 10, 0.3 + Math.random() * 2, (Math.random() - 0.5) * 3.7);
    scene.add(m);
    floaters.push(m);
  }

  function size() {
    const r = canvas.getBoundingClientRect();
    const w = Math.max(1, r.width);
    const h = Math.max(1, r.height);
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.position.z = innerWidth < 700 ? 15.5 : 13.7;
    camera.position.y = innerWidth < 700 ? 6.7 : 5.5;
    camera.updateProjectionMatrix();
    renderFrame(0);
  }
  new ResizeObserver(size).observe(canvas);
  size();
  requestAnimationFrame(frame);
}

function renderFrame(t) {
  if (!renderer || !scene || !camera) return;
  const animate = motionAllowed();
  const time = t * 0.001;
  if (animate) {
    attacker.object.position.y = 0.025 * Math.sin(time * 2);
    gateway.object.rotation.y = time * 0.35;
    model.object.rotation.y = time * 0.2;
    shield.scale.setScalar(1 + Math.sin(time * 1.4) * 0.012);
    shieldWire.rotation.y = -time * 0.08;
    for (const s of sparks) {
      s.material.opacity = 0.15 + 0.4 * (0.5 + 0.5 * Math.sin(time * 3 + s.position.x * 3));
      s.scale.setScalar(active ? 1.4 : 1);
    }
    for (const f of floaters) f.position.y = 0.3 + Math.abs(Math.sin(time * 0.35 + f.position.x)) * 1.5;
    for (const p of packets) {
      p.offset = (p.offset + p.speed * 0.008 * pressure) % 1;
      const curve = p.route === 'in' ? inCurve : p.route === 'out' ? outCurve : returnCurve;
      p.mesh.position.copy(curve.getPoint(p.offset));
      if (p.route === 'in') {
        p.mesh.material = active && p.offset > 0.64 ? flowMats.guard : flowMats.attack;
        p.mesh.scale.setScalar(pressure === 3 ? 1.2 : 1);
      } else {
        p.mesh.material = flowMats.safe;
      }
    }
    if (running) {
      camera.position.x = Math.sin(time * 0.25) * 0.13;
      camera.lookAt(0, 0.7, 0);
    }
  } else {
    attacker.object.position.y = 0;
    camera.position.x = 0;
    camera.lookAt(0, 0.7, 0);
    for (const p of packets) {
      const curve = p.route === 'in' ? inCurve : p.route === 'out' ? outCurve : returnCurve;
      p.mesh.position.copy(curve.getPoint(p.offset));
    }
  }
  renderer.render(scene, camera);
}

function frame(t) {
  requestAnimationFrame(frame);
  if (motionAllowed()) {
    renderFrame(t);
  }
}

initScene();
updateMotionButton();

reducedMotionQuery.addEventListener('change', (e) => {
  prefersReduced = e.matches;
  updateMotionButton();
  renderFrame(0);
});

if (toggleMotionBtn) {
  toggleMotionBtn.addEventListener('click', () => {
    if (prefersReduced) return;
    userPaused = !userPaused;
    updateMotionButton();
    renderFrame(0);
  });
}

const steps = [...document.querySelectorAll('.step')];
function setStage(n) {
  steps.forEach((el, i) => {
    el.classList.toggle('active', i === n);
    el.classList.toggle('done', i < n);
  });
  if (gateway && n >= 0) gateway.group.scale.setScalar(n === 1 || n === 2 ? 1.06 : 1);
  if (!motionAllowed()) renderFrame(0);
}

const range = document.querySelector('#traffic-pressure');
range.addEventListener('input', () => {
  pressure = Number(range.value);
  active = pressure > 1;
  const count = pressure === 3 ? 8 : pressure === 2 ? 3 : 1;
  document.querySelector('#pressure-value').textContent = `${count} request${count === 1 ? '' : 's'}`;
  document.querySelector('#scene-mode').textContent =
    pressure === 3 ? 'BURST TEST (8 REQUESTS)' : pressure === 2 ? 'MULTI-REQUEST (3 REQUESTS)' : 'PASS-THROUGH ACTIVE';
});

const btn = document.querySelector('#walkthrough');
btn.addEventListener('click', async () => {
  if (running) return;
  running = true;
  active = true;
  btn.disabled = true;
  btn.textContent = 'Sending protected inference…';
  setStage(0);
  const stepDelay = motionAllowed() ? 280 : 0;
  for (let i = 0; i < 4; i++) {
    if (stepDelay) await new Promise((r) => setTimeout(r, stepDelay));
    setStage(i + 1);
  }
  try {
    const mr = await fetch('/api/model');
    const modelInfo = await mr.json();
    if (!mr.ok) throw Error(modelInfo.error || 'Could not load active model');
    let prediction;
    const count = pressure === 3 ? 8 : pressure === 2 ? 3 : 1;
    for (let i = 0; i < count; i++) {
      const headers = { 'Content-Type': 'application/json' };
      const apiKey = sessionStorage.getItem('modelguard_api_key');
      if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
      const r = await fetch('/gateway/predict', {
        method: 'POST',
        headers,
        body: JSON.stringify({ features: modelInfo.model.input_defaults }),
      });
      prediction = await r.json();
      if (!r.ok) {
        const err = Error(prediction.error || `Rejected (${r.status})`);
        err.status = r.status;
        err.payload = prediction;
        throw err;
      }
    }
    document.querySelector('#risk-label').textContent = 'Prediction passed through';
    document.querySelector('#risk-detail').textContent = `${modelInfo.model.name} · ${prediction.request_id} (${prediction.latency_ms} ms)`;
    document.querySelector('#policy-summary').textContent = `Checks passed. Output from active model: ${JSON.stringify(
      prediction.prediction ?? prediction.label
    )}. Original model behavior preserved.`;
    document.querySelector('#active-model-title').textContent = modelInfo.model.name;
    document.querySelector('#scene-mode').textContent = modelInfo.protection.output_defense_enabled
      ? 'CHECKS PASSED · PROBABILITIES QUANTIZED'
      : 'CHECKS PASSED · OUTPUT UNCHANGED';
    document.querySelector('#toast').textContent = `Protected inference returned from ${modelInfo.model.name}`;
    document.querySelector('#toast').classList.add('show');
    setTimeout(() => document.querySelector('#toast').classList.remove('show'), 2800);
    setTimeout(() => setStage(-1), 1600);
  } catch (e) {
    const throttled = e.status === 429 || e.payload?.policy_action === 'throttled';
    document.querySelector('#risk-label').textContent = throttled ? 'Request throttled (429)' : 'Inference rejected';
    document.querySelector('#risk-detail').textContent = e.message;
    document.querySelector('#scene-mode').textContent = throttled ? 'RATE LIMIT · HTTP 429' : 'POLICY REJECTED';
  } finally {
    running = false;
    btn.disabled = false;
    btn.innerHTML = '↗ &nbsp; SEND PROTECTED PREDICTION';
  }
});

const menuBtn = document.querySelector('#menu');
menuBtn.addEventListener('click', () => {
  const open = document.querySelector('#sidebar').classList.toggle('open');
  menuBtn.setAttribute('aria-expanded', String(open));
});

(async () => {
  try {
    const r = await fetch('/api/model');
    const s = await r.json();
    document.querySelector('#api-status').textContent = 'Protected model · ready';
    document.querySelector('#active-model-title').textContent = `${s.model.name} (${s.model.format})`;
    document.querySelector('#policy-summary').textContent = `Auth: ${
      s.protection.auth_required ? 'Bearer key required' : 'Optional/off'
    }. Rate cap: ${s.protection.rate_limit_enabled ? `${s.protection.requests_per_minute} req/min` : 'Disabled'}. Output policy: ${s.protection.output_defense || (s.protection.pass_through ? 'pass-through' : 'configured defense')}.`;
    document.querySelector('#risk-label').textContent = 'Protection ready';
    document.querySelector('#risk-detail').textContent = `Model ID ${s.model.model_id}`;
  } catch {
    document.querySelector('#api-status').textContent = 'Model offline';
    document.querySelector('#policy-summary').textContent = 'Start the local server with python server.py to serve the protected model.';
  }
})();

import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const canvas = document.querySelector('#protection-scene');
const fallback = document.querySelector('#webgl-fallback');
const sceneCard = document.querySelector('.scene-card');
const motionButton = document.querySelector('#toggle-motion');
const runButton = document.querySelector('#walkthrough');
const normalButton = document.querySelector('#scenario-normal');
const patternedButton = document.querySelector('#scenario-patterned');
const resultTitle = document.querySelector('#risk-label');
const resultDetail = document.querySelector('#risk-detail');
const progress = document.querySelector('#demo-progress');
const modeLabel = document.querySelector('#scene-mode');
const motionPreference = window.matchMedia('(prefers-reduced-motion: reduce)');

let pausedByUser = false;
let reducedMotion = motionPreference.matches;
let renderer;
let scene;
let camera;
let clock;
let client;
let clientAvatar;
let clientMixer;
let clientActions = {};
let gate;
let serverRack;
let shield;
let paths = {};
let packets = [];
let glows = [];
let currentScenario = 'everyday';
let busy = false;
let pulse = 0;

const canAnimate = () => !reducedMotion && !pausedByUser;

function setStatus(text, detail = '') {
  if (resultTitle) resultTitle.textContent = text;
  if (resultDetail) resultDetail.textContent = detail;
}

function setStage(index) {
  document.querySelectorAll('.plain-step').forEach((step, i) => {
    step.classList.toggle('is-current', i === index);
    step.classList.toggle('is-done', i < index);
  });
}

function setScenario(value) {
  currentScenario = value;
  const ordinary = value === 'everyday';
  normalButton?.classList.toggle('is-selected', ordinary);
  normalButton?.setAttribute('aria-pressed', String(ordinary));
  patternedButton?.classList.toggle('is-selected', !ordinary);
  patternedButton?.setAttribute('aria-pressed', String(!ordinary));
  sceneCard?.classList.toggle('is-patterned', !ordinary);
  if (modeLabel) modeLabel.textContent = ordinary ? 'Everyday example selected' : 'Repeated-query example selected';
  setTrafficStyle(!ordinary);
}

function setTrafficStyle(patterned) {
  const color = patterned ? new THREE.Color('#ff9d73') : new THREE.Color('#86f7c8');
  packets.forEach((packet) => packet.material.color.copy(color));
  if (clientActions.Idle && clientActions.Walking && clientActions.Running) {
    const action = patterned ? clientActions.Running : clientActions.Walking;
    Object.values(clientActions).forEach((item) => item.fadeOut(0.18));
    action.reset().fadeIn(0.18).play();
  }
}

function addLights() {
  scene.add(new THREE.HemisphereLight(0xa7c8ff, 0x101725, 1.35));
  const key = new THREE.DirectionalLight(0xe5f2ff, 3.0);
  key.position.set(-4, 8, 7);
  key.castShadow = true;
  key.shadow.mapSize.set(1024, 1024);
  scene.add(key);
  const cyan = new THREE.PointLight(0x58d9ff, 38, 12, 2);
  cyan.position.set(-1.4, 2.8, 2.6);
  scene.add(cyan);
  const green = new THREE.PointLight(0x5af0b8, 24, 9, 2);
  green.position.set(4.0, 2.0, 1.4);
  scene.add(green);
  const warm = new THREE.PointLight(0xffa66f, 12, 8, 2);
  warm.position.set(-4.0, 1.8, 1.2);
  scene.add(warm);
}

function makePlatform(x, color) {
  const group = new THREE.Group();
  group.position.x = x;
  const base = new THREE.Mesh(
    new THREE.CylinderGeometry(0.93, 1.02, 0.24, 64),
    new THREE.MeshStandardMaterial({ color: 0x17263a, metalness: 0.76, roughness: 0.27 })
  );
  base.position.y = 0.12;
  base.castShadow = true;
  base.receiveShadow = true;
  group.add(base);
  const top = new THREE.Mesh(
    new THREE.CylinderGeometry(0.82, 0.93, 0.06, 64),
    new THREE.MeshStandardMaterial({ color: 0x273b54, metalness: 0.55, roughness: 0.3 })
  );
  top.position.y = 0.27;
  group.add(top);
  const ring = new THREE.Mesh(
    new THREE.TorusGeometry(0.88, 0.023, 10, 96),
    new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 1.6, metalness: 0.25, roughness: 0.25 })
  );
  ring.rotation.x = Math.PI / 2;
  ring.position.y = 0.31;
  group.add(ring);
  scene.add(group);
  return group;
}

function createGate() {
  const group = new THREE.Group();
  const frameMat = new THREE.MeshStandardMaterial({ color: 0x243953, metalness: 0.78, roughness: 0.22 });
  const glowMat = new THREE.MeshStandardMaterial({ color: 0x65dfff, emissive: 0x148cae, emissiveIntensity: 2.1, metalness: 0.28, roughness: 0.2 });
  for (const side of [-1, 1]) {
    const pillar = new THREE.Mesh(new THREE.BoxGeometry(0.16, 2.25, 0.28), frameMat);
    pillar.position.set(side * 0.78, 1.42, 0);
    pillar.castShadow = true;
    group.add(pillar);
    const strip = new THREE.Mesh(new THREE.BoxGeometry(0.035, 1.9, 0.3), glowMat);
    strip.position.set(side * 0.78, 1.42, 0.16);
    group.add(strip);
    const foot = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.12, 0.46), frameMat);
    foot.position.set(side * 0.78, 0.36, 0);
    group.add(foot);
  }
  const header = new THREE.Mesh(new THREE.BoxGeometry(1.72, 0.17, 0.3), frameMat);
  header.position.set(0, 2.58, 0);
  group.add(header);
  const headerLine = new THREE.Mesh(new THREE.BoxGeometry(1.28, 0.035, 0.32), glowMat);
  headerLine.position.set(0, 2.58, 0.16);
  group.add(headerLine);

  const shieldShape = new THREE.Shape();
  shieldShape.moveTo(0, 0.72);
  shieldShape.lineTo(0.56, 0.52);
  shieldShape.lineTo(0.48, -0.18);
  shieldShape.quadraticCurveTo(0.34, -0.57, 0, -0.75);
  shieldShape.quadraticCurveTo(-0.34, -0.57, -0.48, -0.18);
  shieldShape.lineTo(-0.56, 0.52);
  shieldShape.closePath();
  const geometry = new THREE.ExtrudeGeometry(shieldShape, { depth: 0.12, bevelEnabled: true, bevelSegments: 3, steps: 1, bevelSize: 0.035, bevelThickness: 0.035 });
  const glass = new THREE.Mesh(geometry, new THREE.MeshPhysicalMaterial({ color: 0x52bce9, emissive: 0x14617e, emissiveIntensity: 0.8, metalness: 0.28, roughness: 0.18, transparent: true, opacity: 0.78, clearcoat: 0.8, side: THREE.DoubleSide }));
  glass.position.set(0, 1.55, 0.28);
  glass.castShadow = true;
  group.add(glass);
  const check = new THREE.Group();
  const bar1 = new THREE.Mesh(new THREE.BoxGeometry(0.09, 0.38, 0.08), new THREE.MeshStandardMaterial({ color: 0xb7ffdf, emissive: 0x48dcae, emissiveIntensity: 1.9, metalness: 0.15, roughness: 0.25 }));
  bar1.rotation.z = -0.72;
  bar1.position.set(-0.11, 1.52, 0.48);
  const bar2 = new THREE.Mesh(new THREE.BoxGeometry(0.09, 0.58, 0.08), bar1.material);
  bar2.rotation.z = 0.72;
  bar2.position.set(0.16, 1.58, 0.48);
  check.add(bar1, bar2);
  group.add(check);
  group.position.x = 0;
  scene.add(group);
  return { group, glass, glowMat };
}

function createModelRack() {
  const group = new THREE.Group();
  const bodyMat = new THREE.MeshStandardMaterial({ color: 0x14243a, metalness: 0.72, roughness: 0.28 });
  const shell = new THREE.Mesh(new THREE.BoxGeometry(1.32, 1.82, 0.86), bodyMat);
  shell.position.y = 1.25;
  shell.castShadow = true;
  shell.receiveShadow = true;
  group.add(shell);
  const face = new THREE.Mesh(new THREE.BoxGeometry(1.13, 1.58, 0.06), new THREE.MeshStandardMaterial({ color: 0x1b3047, metalness: 0.52, roughness: 0.3 }));
  face.position.set(0, 1.25, 0.46);
  group.add(face);
  const ledMaterial = new THREE.MeshStandardMaterial({ color: 0x6cf5cc, emissive: 0x33bd91, emissiveIntensity: 2.3, roughness: 0.22 });
  for (let row = 0; row < 5; row++) {
    const slot = new THREE.Mesh(new THREE.BoxGeometry(0.82, 0.13, 0.035), new THREE.MeshStandardMaterial({ color: 0x0b1625, metalness: 0.2, roughness: 0.45 }));
    slot.position.set(0, 0.7 + row * 0.24, 0.505);
    group.add(slot);
    for (let col = 0; col < 3; col++) {
      const led = new THREE.Mesh(new THREE.SphereGeometry(0.027, 12, 10), ledMaterial);
      led.position.set(-0.31 + col * 0.15, 0.7 + row * 0.24, 0.54);
      group.add(led);
    }
  }
  const topCore = new THREE.Mesh(new THREE.OctahedronGeometry(0.18, 1), new THREE.MeshPhysicalMaterial({ color: 0x8dffe2, emissive: 0x32bd98, emissiveIntensity: 1.5, metalness: 0.24, roughness: 0.16, clearcoat: 0.9 }));
  topCore.position.set(0, 2.36, 0);
  group.add(topCore);
  group.position.x = 3.75;
  scene.add(group);
  return { group, core: topCore };
}

function createPath(points, color) {
  const curve = new THREE.CatmullRomCurve3(points.map((point) => new THREE.Vector3(...point)));
  const tube = new THREE.Mesh(
    new THREE.TubeGeometry(curve, 90, 0.022, 8, false),
    new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.5 })
  );
  scene.add(tube);
  return curve;
}

function createScene() {
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: 'high-performance' });
  } catch {
    renderer = null;
  }
  if (!renderer) {
    if (canvas) canvas.hidden = true;
    if (fallback) fallback.hidden = false;
    if (motionButton) motionButton.hidden = true;
    return;
  }

  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
  renderer.setClearColor(0x07111f, 1);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;

  scene = new THREE.Scene();
  scene.background = new THREE.Color('#07111f');
  scene.fog = new THREE.FogExp2('#07111f', 0.035);
  camera = new THREE.PerspectiveCamera(33, 1, 0.1, 80);
  camera.position.set(0, 4.5, 12.6);
  camera.lookAt(0, 1.1, 0);
  clock = new THREE.Clock();
  addLights();

  const floor = new THREE.Mesh(
    new THREE.PlaneGeometry(30, 20),
    new THREE.MeshStandardMaterial({ color: 0x101d2e, metalness: 0.34, roughness: 0.7 })
  );
  floor.rotation.x = -Math.PI / 2;
  floor.position.y = -0.02;
  floor.receiveShadow = true;
  scene.add(floor);

  const grid = new THREE.GridHelper(22, 44, 0x1d4260, 0x14283e);
  grid.position.y = 0.005;
  grid.material.transparent = true;
  grid.material.opacity = 0.34;
  scene.add(grid);

  const platformClient = makePlatform(-3.85, 0xffb071);
  const platformGate = makePlatform(0, 0x5bdcff);
  const platformModel = makePlatform(3.75, 0x6df2c0);
  client = { group: platformClient, bob: null };
  gate = createGate();
  serverRack = createModelRack();
  shield = gate.glass;

  const warmPath = createPath([[-2.95, 0.67, 0.2], [-2.1, 0.88, 0.2], [-1.0, 0.72, 0.2]], 0xffb071);
  const greenPath = createPath([[1.0, 0.72, 0.2], [2.05, 0.92, 0.2], [2.92, 0.69, 0.2]], 0x6df2c0);
  paths = { inbound: warmPath, outbound: greenPath };

  for (let i = 0; i < 28; i++) {
    const geometry = new THREE.SphereGeometry(i % 4 === 0 ? 0.055 : 0.036, 12, 10);
    const material = new THREE.MeshBasicMaterial({ color: i % 4 === 0 ? 0xffb071 : 0x6df2c0, transparent: true, opacity: 0.92 });
    const mesh = new THREE.Mesh(geometry, material);
    scene.add(mesh);
    packets.push({ mesh, progress: i / 28, direction: i % 5 === 0 ? 'outbound' : 'inbound', speed: 0.12 + (i % 4) * 0.018 });
  }

  for (let i = 0; i < 50; i++) {
    const dot = new THREE.Mesh(new THREE.SphereGeometry(0.012 + (i % 3) * 0.004, 7, 6), new THREE.MeshBasicMaterial({ color: i % 2 ? 0x75cfff : 0xa7baff, transparent: true, opacity: 0.42 }));
    dot.position.set((Math.random() - 0.5) * 15, 1.2 + Math.random() * 4.2, -2.2 - Math.random() * 3);
    scene.add(dot);
    glows.push(dot);
  }

  const resize = () => {
    if (!canvas || !renderer) return;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(1, rect.width);
    const height = Math.max(1, rect.height);
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.position.z = width < 600 ? 15.5 : width < 900 ? 14.2 : 12.6;
    camera.position.y = width < 600 ? 5.1 : 4.5;
    camera.updateProjectionMatrix();
    renderer.render(scene, camera);
  };
  new ResizeObserver(resize).observe(canvas);
  window.addEventListener('orientationchange', resize);
  resize();
  loadClientAsset();
  requestAnimationFrame(renderLoop);
}

function loadClientAsset() {
  const loader = new GLTFLoader();
  loader.load(
    '/static-assets/gltf-assets/RobotExpressive.glb',
    (gltf) => {
      const avatar = gltf.scene;
      avatar.traverse((node) => {
        if (node.isMesh) {
          node.castShadow = true;
          node.receiveShadow = true;
          if (node.material) {
            node.material.metalness = Math.min(node.material.metalness ?? 0, 0.28);
            node.material.roughness = Math.max(node.material.roughness ?? 0.5, 0.34);
          }
        }
      });
      const bounds = new THREE.Box3().setFromObject(avatar);
      const size = bounds.getSize(new THREE.Vector3());
      const scale = 1.85 / Math.max(size.y, 0.001);
      avatar.scale.setScalar(scale);
      avatar.position.y = -bounds.min.y * scale + 0.3;
      avatar.rotation.y = 0.55;
      client.group.add(avatar);
      clientAvatar = avatar;
      if (gltf.animations?.length) {
        clientMixer = new THREE.AnimationMixer(avatar);
        for (const clip of gltf.animations) clientActions[clip.name] = clientMixer.clipAction(clip);
        const defaultClip = clientActions.Idle || gltf.animations[0];
        if (defaultClip instanceof THREE.AnimationAction) defaultClip.play();
        else clientMixer.clipAction(defaultClip).play();
        setTrafficStyle(currentScenario === 'repeated');
      }
    },
    undefined,
    () => {
      // A procedural fallback keeps the walkthrough usable if the bundled CC0 asset cannot load.
      const fallbackUser = new THREE.Group();
      const coat = new THREE.Mesh(new THREE.CapsuleGeometry(0.29, 0.7, 8, 18), new THREE.MeshStandardMaterial({ color: 0x7596c8, metalness: 0.24, roughness: 0.4 }));
      coat.position.y = 0.86;
      const head = new THREE.Mesh(new THREE.SphereGeometry(0.25, 24, 18), new THREE.MeshStandardMaterial({ color: 0xd4b89b, roughness: 0.62 }));
      head.position.y = 1.5;
      fallbackUser.add(coat, head);
      client.group.add(fallbackUser);
      clientAvatar = fallbackUser;
    }
  );
}

function renderLoop() {
  requestAnimationFrame(renderLoop);
  if (!renderer || !scene || !camera) return;
  const delta = Math.min(clock.getDelta(), 0.05);
  const time = clock.elapsedTime;
  if (canAnimate()) {
    if (clientMixer) clientMixer.update(delta);
    if (clientAvatar) clientAvatar.position.y += Math.sin(time * 2.4) * 0.0008;
    if (gate?.group) gate.group.rotation.y = Math.sin(time * 0.35) * 0.025;
    if (serverRack?.core) serverRack.core.rotation.y = time * 0.42;
    if (shield) shield.material.emissiveIntensity = 0.65 + Math.sin(time * 2.2) * 0.18;
    glows.forEach((dot, index) => { dot.material.opacity = 0.25 + 0.2 * (0.5 + Math.sin(time * 1.2 + index)); });
    for (const packet of packets) {
      const path = paths[packet.direction];
      packet.progress = (packet.progress + packet.speed * delta * (currentScenario === 'repeated' ? 2.2 : 0.8)) % 1;
      packet.mesh.position.copy(path.getPoint(packet.progress));
      const isRisk = currentScenario === 'repeated' && packet.direction === 'inbound';
      packet.mesh.material.color.set(isRisk ? 0xff9d73 : (packet.direction === 'inbound' ? 0xffc07d : 0x75f0c1));
      packet.mesh.scale.setScalar(isRisk ? 1.25 : 1);
    }
  }
  renderer.render(scene, camera);
}

function setMotionButton() {
  if (!motionButton) return;
  const paused = pausedByUser || reducedMotion;
  motionButton.setAttribute('aria-pressed', String(paused));
  motionButton.textContent = reducedMotion ? 'Reduced motion on' : pausedByUser ? 'Resume motion' : 'Pause motion';
}

motionPreference.addEventListener('change', (event) => {
  reducedMotion = event.matches;
  setMotionButton();
});
motionButton?.addEventListener('click', () => {
  if (reducedMotion) return;
  pausedByUser = !pausedByUser;
  setMotionButton();
});

normalButton?.addEventListener('click', () => setScenario('everyday'));
patternedButton?.addEventListener('click', () => setScenario('repeated'));

function buildInputs(defaults, count, patterned) {
  const base = Array.isArray(defaults) && defaults.length ? defaults.map(Number) : [0.5, 0.5, 0.5, 0.5];
  if (base.some((value) => !Number.isFinite(value))) throw new Error('The active model has invalid example inputs.');
  if (patterned) return Array.from({ length: count }, () => [...base]);
  return Array.from({ length: count }, (_, index) => base.map((value, featureIndex) => {
    const cycle = ((index * 3 + featureIndex * 2) % 5) - 2;
    const scale = Math.max(0.05, Math.abs(value) * 0.08);
    return Number((value + cycle * scale).toFixed(5));
  }));
}

async function readJson(response) {
  try { return await response.json(); } catch { return {}; }
}

async function runDemo() {
  if (busy) return;
  busy = true;
  const patterned = currentScenario === 'repeated';
  const requestCount = patterned ? 20 : 6;
  runButton.disabled = true;
  runButton.innerHTML = 'Running example… <span aria-hidden="true">◌</span>';
  const steps = [...document.querySelectorAll('.plain-step')];
  steps.forEach((step) => step.classList.remove('is-current', 'is-done'));
  setStatus(patterned ? 'Testing repeated requests' : 'Sending varied examples', `${requestCount} made-up inputs will be sent only to this local ModelGuard server.`);
  if (progress) progress.textContent = `Preparing ${requestCount} local example requests…`;
  try {
    const modelResponse = await fetch('/api/model', { cache: 'no-store' });
    const modelInfo = await readJson(modelResponse);
    if (!modelResponse.ok) throw new Error(modelInfo.error || 'The local server did not return model details.');
    const inputs = buildInputs(modelInfo.model?.input_defaults, requestCount, patterned);
    const apiKey = sessionStorage.getItem('modelguard_api_key');
    let passed = 0;
    let flagged = 0;
    let rejected = 0;
    let latestResult = null;
    let firstError = null;
    for (let index = 0; index < inputs.length; index++) {
      if (index === 0) setStage(0);
      if (index === 1) setStage(1);
      if (index === 2) setStage(2);
      const headers = { 'Content-Type': 'application/json' };
      if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
      const response = await fetch('/api/predict', {
        method: 'POST',
        headers,
        body: JSON.stringify({ features: inputs[index] }),
      });
      const body = await readJson(response);
      latestResult = body;
      if (response.ok) {
        passed += 1;
        if (body.monitor_alert || body.policy_action === 'pass_through_flagged') flagged += 1;
      } else {
        rejected += 1;
        firstError ||= { status: response.status, body };
      }
      if (progress) progress.textContent = `Request ${index + 1} of ${requestCount} · ${passed} passed · ${flagged} flagged · ${rejected} rejected`;
      if (response.status === 401 || response.status === 429) break;
    }
    setStage(3);
    if (firstError) {
      const status = firstError.status;
      const message = firstError.body.error || `Request returned HTTP ${status}.`;
      setStatus(status === 429 ? 'The rate limit stopped the example' : status === 401 ? 'This demo needs an API key' : 'Some example requests were rejected', message);
      if (modeLabel) modeLabel.textContent = status === 429 ? 'Request limit reached' : `HTTP ${status}`;
    } else if (patterned) {
      if (flagged > 0) {
        setStatus('Repeated pattern noticed', `${flagged} of ${passed} responses included a monitor signal. This is a traffic-pattern signal—not a judgment about a person.`);
      } else {
        setStatus('Requests passed without a warning', 'This experimental monitor may not catch every pattern. No conclusion about a person is possible.');
      }
      if (modeLabel) modeLabel.textContent = flagged ? 'Pattern signal · reversible' : 'No pattern signal this run';
    } else {
      setStatus('Example requests completed', `${passed} varied example requests passed. This small demo does not establish real-world false-positive rates.`);
      if (modeLabel) modeLabel.textContent = 'Varied sample · demo only';
    }
    const latency = Number(latestResult?.latency_ms);
    const latencyNote = Number.isFinite(latency) ? ` Last request: ${latency.toFixed(1)} ms.` : '';
    if (progress) progress.textContent += latencyNote;
    if (modelInfo.model?.name) document.querySelector('#active-model-title').textContent = modelInfo.model.name;
  } catch (error) {
    setStatus('Could not run the local example', error?.message || 'Check that the local ModelGuard server is running.');
    if (progress) progress.textContent = 'No result. Check the local server and try again.';
    if (modeLabel) modeLabel.textContent = 'Demo unavailable';
  } finally {
    setStage(-1);
    busy = false;
    runButton.disabled = false;
    runButton.innerHTML = 'Run this example <span aria-hidden="true">→</span>';
  }
}

runButton?.addEventListener('click', runDemo);

document.querySelector('#menu')?.addEventListener('click', () => {
  const isOpen = document.querySelector('#sidebar')?.classList.toggle('open');
  document.querySelector('#menu')?.setAttribute('aria-expanded', String(Boolean(isOpen)));
});

async function loadStatus() {
  try {
    const [healthResponse, modelResponse] = await Promise.all([
      fetch('/api/health', { cache: 'no-store' }),
      fetch('/api/model', { cache: 'no-store' }),
    ]);
    const health = await readJson(healthResponse);
    const modelInfo = await readJson(modelResponse);
    if (!healthResponse.ok || !modelResponse.ok) throw new Error('Local model status is unavailable.');
    const textReady = health.text_model_available;
    document.querySelector('#api-status').textContent = textReady ? 'Local models ready' : 'Local demo ready';
    document.querySelector('#active-model-title').textContent = modelInfo.model?.name || 'Local demo model';
    document.querySelector('#policy-summary').textContent = `${modelInfo.protection?.requests_per_minute ?? '—'} requests/minute for the protected demo API. Example inputs are synthetic and stay on this computer.`;
  } catch {
    document.querySelector('#api-status').textContent = 'Local server offline';
    document.querySelector('#active-model-title').textContent = 'No local model connected';
    document.querySelector('#policy-summary').textContent = 'Start the local ModelGuard server, then refresh this page.';
  }
}

setScenario('everyday');
setMotionButton();
createScene();
loadStatus();

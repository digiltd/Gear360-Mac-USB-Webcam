import * as THREE from "three";
import { VRButton } from "three/addons/webxr/VRButton.js";

const statusEl = document.getElementById("status");
const startEl = document.getElementById("start");
const setStatus = (t) => { statusEl.textContent = t; };

// ── Scene: camera at the centre of an inside-out video sphere ──────────────
const renderer = new THREE.WebGLRenderer({ antialias: false });
renderer.setPixelRatio(window.devicePixelRatio);
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.xr.enabled = true;
document.body.appendChild(renderer.domElement);
document.body.appendChild(VRButton.createButton(renderer));

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(75, window.innerWidth / window.innerHeight, 0.05, 1000);
scene.add(camera);                                // lets us attach head-locked (HUD) objects to it

const video = document.createElement("video");
video.autoplay = true;
video.muted = true;
video.playsInline = true;

const texture = new THREE.VideoTexture(video);
texture.minFilter = THREE.LinearFilter;
texture.generateMipmaps = false;                  // raw values: effects run in display space

// Effects run on the headset GPU. Uniform names match {"type":"effect","name":...}.
const uniforms = {
  map:        { value: texture },
  exposure:   { value: 1.0 },
  contrast:   { value: 1.0 },
  saturation: { value: 1.0 },
  vignette:   { value: 0.0 },                     // head-locked: darkens towards the view edges
  tint:       { value: new THREE.Vector3(1, 1, 1) },
};
const sphereMat = new THREE.ShaderMaterial({
  uniforms,
  vertexShader: /* glsl */`
    varying vec2 vUv; varying vec3 vView;
    void main() {
      vUv = uv;
      vec4 mv = modelViewMatrix * vec4(position, 1.0);
      vView = mv.xyz;
      gl_Position = projectionMatrix * mv;
    }`,
  fragmentShader: /* glsl */`
    uniform sampler2D map;
    uniform float exposure, contrast, saturation, vignette;
    uniform vec3 tint;
    varying vec2 vUv; varying vec3 vView;
    void main() {
      vec3 c = texture2D(map, vUv).rgb * exposure * tint;
      c = (c - 0.5) * contrast + 0.5;
      float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
      c = mix(vec3(l), c, saturation);
      float facing = -normalize(vView).z;         // 1 = looking straight at this point
      c *= 1.0 - vignette * smoothstep(0.95, 0.55, facing);
      gl_FragColor = vec4(max(c, 0.0), 1.0);
    }`,
  side: THREE.FrontSide,
  depthWrite: false,
});

const sphereGeo = new THREE.SphereGeometry(500, 64, 32);
sphereGeo.scale(-1, 1, 1);                        // view the texture from inside
const sphere = new THREE.Mesh(sphereGeo, sphereMat);
sphere.rotation.y = -Math.PI / 2;                 // centre of the equirect (front lens) -> straight ahead (-Z)
sphere.renderOrder = -1;
scene.add(sphere);

// ── Overlays ───────────────────────────────────────────────────────────────
// Direction convention (matches the stitcher): lon 0 = front lens = straight ahead,
// lon +90 = right, lat +90 = up. Distances in metres.
const overlays = new Map();                       // id -> { obj, timer }
const world = new THREE.Group();                  // world-locked objects
scene.add(world);

function dirFromLonLat(lonDeg, latDeg, dist) {
  const lon = THREE.MathUtils.degToRad(lonDeg), lat = THREE.MathUtils.degToRad(latDeg);
  return new THREE.Vector3(Math.sin(lon) * Math.cos(lat), Math.sin(lat), -Math.cos(lon) * Math.cos(lat))
    .multiplyScalar(dist);
}

function makeLabel(text, color = "#ffffff", bg = "rgba(0,0,0,0.55)") {
  const pad = 24, fontPx = 64;
  const c = document.createElement("canvas");
  const ctx = c.getContext("2d");
  ctx.font = `600 ${fontPx}px system-ui, sans-serif`;
  const lines = String(text).split("\n");
  const w = Math.ceil(Math.max(...lines.map((l) => ctx.measureText(l).width))) + pad * 2;
  const h = Math.ceil(lines.length * fontPx * 1.25) + pad * 2;
  c.width = w; c.height = h;
  ctx.font = `600 ${fontPx}px system-ui, sans-serif`;
  ctx.textBaseline = "top";
  if (bg) {
    ctx.fillStyle = bg;
    ctx.beginPath(); ctx.roundRect(0, 0, w, h, 28); ctx.fill();
  }
  ctx.fillStyle = color;
  lines.forEach((l, i) => ctx.fillText(l, pad, pad + i * fontPx * 1.25));
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthTest: false });
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1, h / w), mat);
  mesh.renderOrder = 10;
  return mesh;
}

function disposeObj(obj) {
  obj.traverse((o) => {
    o.geometry?.dispose();
    if (o.material) { o.material.map?.dispose(); o.material.dispose(); }
  });
}

function removeOverlay(id) {
  const e = overlays.get(id);
  if (!e) return;
  clearTimeout(e.timer);
  e.obj.parent?.remove(e.obj);
  disposeObj(e.obj);
  overlays.delete(id);
}

function addOverlay(id, obj, ttl) {
  removeOverlay(id);
  const e = { obj, timer: ttl ? setTimeout(() => removeOverlay(id), ttl * 1000) : null };
  overlays.set(id, e);
}

function showText(m) {
  const mesh = makeLabel(m.text ?? "", m.color, m.bg === undefined ? undefined : m.bg);
  const size = m.size ?? (m.mode === "world" ? 1.2 : 0.7);
  mesh.scale.setScalar(size);
  if (m.mode === "world") {
    mesh.position.copy(dirFromLonLat(m.lon ?? 0, m.lat ?? 0, m.dist ?? 6));
    mesh.lookAt(0, 0, 0);                         // Object3D.lookAt points +Z (the plane's front) at the viewer
    world.add(mesh);
  } else {
    const p = m.pos ?? [0, -0.35, -1.5];
    mesh.position.set(p[0], p[1], p[2]);
    camera.add(mesh);                             // head-locked
  }
  addOverlay(m.id, mesh, m.ttl);
}

function showMarker(m) {
  const color = new THREE.Color(m.color ?? "#ffcc00");
  const g = new THREE.Group();
  const ring = new THREE.Mesh(
    new THREE.RingGeometry(0.42, 0.5, 48),
    new THREE.MeshBasicMaterial({ color, transparent: true, depthTest: false, side: THREE.DoubleSide }));
  ring.renderOrder = 10;
  g.add(ring);
  if (m.label) {
    const lab = makeLabel(m.label, m.color ?? "#ffcc00");
    lab.scale.setScalar(1.6);
    lab.position.y = 0.95;
    g.add(lab);
  }
  g.position.copy(dirFromLonLat(m.lon ?? 0, m.lat ?? 0, m.dist ?? 6));
  g.scale.setScalar(m.size ?? 0.6);
  g.lookAt(0, 0, 0);
  g.userData.pulse = true;
  world.add(g);
  addOverlay(m.id, g, m.ttl);
}

// ── Control messages from Python (see XrStreamer in utils/xr_output.py) ────
function handleMessage(m) {
  switch (m.type) {
    case "text":   showText(m); break;
    case "marker": showMarker(m); break;
    case "remove": removeOverlay(m.id); break;
    case "clear":  [...overlays.keys()].forEach(removeOverlay); break;
    case "effect": {
      const u = uniforms[m.name];
      if (!u) { console.warn("unknown effect", m.name); break; }
      if (m.name === "tint") u.value.set(...(m.value ?? [1, 1, 1]));
      else u.value = Number(m.value);
      break;
    }
    case "reset_effects":
      uniforms.exposure.value = uniforms.contrast.value = uniforms.saturation.value = 1;
      uniforms.vignette.value = 0; uniforms.tint.value.set(1, 1, 1);
      break;
    default: console.log("ctrl message", m);
  }
}

// ── Look/interaction events back to Python ─────────────────────────────────
let ctrl = null;
const send = (obj) => { if (ctrl && ctrl.readyState === "open") ctrl.send(JSON.stringify(obj)); };

function lonLatOf(dir) {                          // inverse of dirFromLonLat
  return {
    lon: THREE.MathUtils.radToDeg(Math.atan2(dir.x, -dir.z)),
    lat: THREE.MathUtils.radToDeg(Math.asin(THREE.MathUtils.clamp(dir.y, -1, 1))),
  };
}

for (const i of [0, 1]) {                         // VR controller trigger / hand pinch
  const c = renderer.xr.getController(i);
  c.addEventListener("selectstart", () => {
    const dir = new THREE.Vector3(0, 0, -1).transformDirection(c.matrixWorld);
    send({ type: "select", hand: i, ...lonLatOf(dir) });
  });
  scene.add(c);
}

// ── Desktop mouse/touch look; a click without dragging sends "select" ──────
let yaw = 0, pitch = 0, dragging = false, moved = 0;
renderer.domElement.addEventListener("pointerdown", () => { dragging = true; moved = 0; });
window.addEventListener("pointerup", (e) => {
  if (dragging && moved < 4 && !renderer.xr.isPresenting) {
    const ndc = new THREE.Vector2((e.clientX / window.innerWidth) * 2 - 1, -(e.clientY / window.innerHeight) * 2 + 1);
    const rc = new THREE.Raycaster(); rc.setFromCamera(ndc, camera);
    send({ type: "select", hand: -1, ...lonLatOf(rc.ray.direction) });
  }
  dragging = false;
});
window.addEventListener("pointermove", (e) => {
  if (!dragging) return;
  moved += Math.abs(e.movementX) + Math.abs(e.movementY);
  yaw += e.movementX * 0.005;
  pitch = Math.max(-1.5, Math.min(1.5, pitch + e.movementY * 0.005));
});
window.addEventListener("resize", () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

let lastPose = 0;
renderer.setAnimationLoop((t) => {
  if (!renderer.xr.isPresenting) camera.rotation.set(pitch, yaw, 0, "YXZ");
  for (const { obj } of overlays.values()) {
    if (obj.userData.pulse) obj.children[0].scale.setScalar(1 + 0.08 * Math.sin(t / 250));
  }
  if (t - lastPose > 200) {                       // 5 Hz head pose for Python-side logic
    lastPose = t;
    const cam = renderer.xr.isPresenting ? renderer.xr.getCamera() : camera;
    const dir = cam.getWorldDirection(new THREE.Vector3());
    send({ type: "pose", ...lonLatOf(dir) });
  }
  renderer.render(scene, camera);
});

// ── WebRTC: video track in, data channel both ways ─────────────────────────
async function connect() {
  const pc = new RTCPeerConnection();             // LAN only: no STUN needed
  pc.addTransceiver("video", { direction: "recvonly" });
  ctrl = pc.createDataChannel("ctrl");
  ctrl.onopen = () => send({ type: "hello" });    // server replays current overlays/effects
  ctrl.onmessage = (e) => handleMessage(JSON.parse(e.data));

  pc.ontrack = (e) => {
    try { e.receiver.playoutDelayHint = 0; } catch {}
    try { e.receiver.jitterBufferTarget = 0; } catch {}
    video.srcObject = e.streams[0] || new MediaStream([e.track]);
    video.play().catch(() => {});
    setStatus("Live");
  };
  pc.onconnectionstatechange = () => setStatus(`Connection: ${pc.connectionState}`);

  await pc.setLocalDescription(await pc.createOffer());
  await new Promise((resolve) => {
    if (pc.iceGatheringState === "complete") return resolve();
    pc.onicegatheringstatechange = () => pc.iceGatheringState === "complete" && resolve();
  });
  const res = await fetch("offer", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sdp: pc.localDescription.sdp, type: pc.localDescription.type }),
  });
  await pc.setRemoteDescription(await res.json());
}

startEl.addEventListener("click", async () => {
  startEl.remove();
  setStatus("Connecting…");
  try { await connect(); } catch (err) { setStatus("Connect failed: " + err); }
});

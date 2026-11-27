import * as THREE from "three";
import { VRButton } from "three/addons/webxr/VRButton.js";

const statusEl = document.getElementById("status");
const startEl = document.getElementById("start");
const setStatus = (t) => { statusEl.textContent = t; };

// ── three.js scene: camera at the centre of an inside-out video sphere ─────
const renderer = new THREE.WebGLRenderer({ antialias: false });
renderer.setPixelRatio(window.devicePixelRatio);
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.xr.enabled = true;
document.body.appendChild(renderer.domElement);
document.body.appendChild(VRButton.createButton(renderer));

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(75, window.innerWidth / window.innerHeight, 0.1, 1000);

const video = document.createElement("video");
video.autoplay = true;
video.muted = true;
video.playsInline = true;

const texture = new THREE.VideoTexture(video);
texture.colorSpace = THREE.SRGBColorSpace;
texture.minFilter = THREE.LinearFilter;
texture.generateMipmaps = false;

const sphereGeo = new THREE.SphereGeometry(500, 64, 32);
sphereGeo.scale(-1, 1, 1);                       // view the texture from inside
const sphere = new THREE.Mesh(sphereGeo, new THREE.MeshBasicMaterial({ map: texture }));
scene.add(sphere);

// Group for overlays/graphics (Phase 2): add objects here.
const overlay = new THREE.Group();
scene.add(overlay);

// ── Desktop mouse/touch look (not used inside the headset) ─────────────────
let yaw = 0, pitch = 0, dragging = false;
renderer.domElement.addEventListener("pointerdown", () => { dragging = true; });
window.addEventListener("pointerup", () => { dragging = false; });
window.addEventListener("pointermove", (e) => {
  if (!dragging) return;
  yaw += e.movementX * 0.005;
  pitch = Math.max(-1.5, Math.min(1.5, pitch + e.movementY * 0.005));
});
window.addEventListener("resize", () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

renderer.setAnimationLoop(() => {
  if (!renderer.xr.isPresenting) camera.rotation.set(pitch, yaw, 0, "YXZ");
  renderer.render(scene, camera);
});

// ── WebRTC: receive the video track, keep a data channel for control ───────
let ctrl = null;

async function connect() {
  const pc = new RTCPeerConnection();               // LAN only: no STUN needed
  pc.addTransceiver("video", { direction: "recvonly" });
  ctrl = pc.createDataChannel("ctrl");
  ctrl.onmessage = (e) => handleMessage(JSON.parse(e.data));

  pc.ontrack = (e) => {
    // Ask for the smallest jitter buffer: lowest latency on a LAN.
    try { e.receiver.playoutDelayHint = 0; } catch {}
    try { e.receiver.jitterBufferTarget = 0; } catch {}
    video.srcObject = e.streams[0] || new MediaStream([e.track]);
    video.play().catch(() => {});
    setStatus("Live");
  };
  pc.onconnectionstatechange = () => setStatus(`Connection: ${pc.connectionState}`);

  await pc.setLocalDescription(await pc.createOffer());
  await new Promise((resolve) => {                  // wait for ICE gathering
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

// Messages from Python (see XrStreamer.broadcast). Extended in Phase 2.
function handleMessage(msg) {
  console.log("ctrl message", msg);
}

startEl.addEventListener("click", async () => {
  startEl.remove();
  setStatus("Connecting…");
  try { await connect(); } catch (err) { setStatus("Connect failed: " + err); }
});

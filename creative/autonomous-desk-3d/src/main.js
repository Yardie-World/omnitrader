import { createScene, ART_W, ART_H } from './scene.js';
import { createUI } from './ui.js';
import { computeState, DURATION, clamp } from './data.js';

const art = document.getElementById('art');
const canvas = document.getElementById('gl');
const stageRoot = document.getElementById('stage-root');
const params = new URLSearchParams(location.search);
const STILL = params.get('still') === '1' || params.get('capture') === '1';

/* Opened from the app (/desk3d/index.html?app=1): show the slim "Back to
   OmniTrader" bar above the stage. Standalone and capture runs stay chrome-free. */
if (params.get('app') === '1' && !STILL) document.body.classList.add('has-appbar');

/* fit the fixed 1080x1350 artboard into the stage area (letterboxed, centred) */
function fit() {
  const s = Math.min(stageRoot.clientWidth / ART_W, stageRoot.clientHeight / ART_H);
  art.style.transform = `translate(-50%, -50%) scale(${s})`;
}
fit();
window.addEventListener('resize', fit);

const pointer = { x: 0, y: 0, tx: 0, ty: 0 };

/* If WebGL is unavailable the glass HUD still renders over a static backdrop. */
let scene = null;
try {
  scene = createScene(canvas);
} catch (err) {
  scene = null;
  art.classList.add('no-webgl');
  console.warn('[autonomous-desk] WebGL unavailable — showing HUD without the 3D layer.', err);
}
const ui = createUI(art);

function render(t) {
  const tt = clamp(t, 0, DURATION);
  const state = computeState(tt);
  ui.update(state, tt, pointer);
  if (scene) scene.update(tt, state, pointer);
}

/* interactive controls (disabled for deterministic capture) */
let playing = !STILL;
let origin = performance.now();
let nowT = parseFloat(params.get('t') || '0') || 0;
let raf = 0;

function loop(now) {
  raf = requestAnimationFrame(loop);
  if (!playing) return;
  nowT = ((now - origin) / 1000) % DURATION;
  pointer.x += (pointer.tx - pointer.x) * 0.06;
  pointer.y += (pointer.ty - pointer.y) * 0.06;
  render(nowT);
}

if (!STILL) {
  art.classList.add('is-interactive');
  const hint = document.getElementById('hint');
  if (hint) hint.textContent = 'move to tilt · space to pause · R to replay';
  window.addEventListener('pointermove', (e) => {
    pointer.tx = (e.clientX / window.innerWidth - 0.5) * 2;
    pointer.ty = (e.clientY / window.innerHeight - 0.5) * 2;
  });
  window.addEventListener('pointerleave', () => { pointer.tx = 0; pointer.ty = 0; });
  window.addEventListener('keydown', (e) => {
    if (e.code === 'Space') {
      e.preventDefault();
      if (playing) {
        playing = false;
      } else {
        playing = true;
        origin = performance.now() - nowT * 1000;
      }
    } else if (e.key === 'r' || e.key === 'R') {
      nowT = 0;
      origin = performance.now();
      playing = true;
      render(0);
    }
  });
  render(nowT);
  raf = requestAnimationFrame(loop);
} else {
  render(nowT);
}

/* capture / automation API */
window.__desk = {
  duration: DURATION,
  width: ART_W,
  height: ART_H,
  seek(t) {
    playing = false;
    pointer.x = 0;
    pointer.y = 0;
    pointer.tx = 0;
    pointer.ty = 0;
    nowT = clamp(t, 0, DURATION);
    render(nowT);
    return nowT;
  },
  play(t = 0) {
    nowT = t;
    origin = performance.now() - t * 1000;
    playing = true;
    return nowT;
  },
  pause() {
    playing = false;
    return nowT;
  },
  get time() { return nowT; },
  ready: false,
};

/* wait for fonts so canvas text + metrics are final before declaring ready */
async function boot() {
  try {
    await Promise.all([
      document.fonts.load('500 16px "Space Grotesk"'),
      document.fonts.load('600 16px "Space Grotesk"'),
      document.fonts.load('700 45px "Space Grotesk"'),
      document.fonts.load('500 12px "JetBrains Mono"'),
      document.fonts.load('600 12px "JetBrains Mono"'),
      document.fonts.load('700 12px "JetBrains Mono"'),
    ]);
    await document.fonts.ready;
  } catch (e) { /* fall back to system fonts */ }
  // redraw once with the loaded fonts (canvas chart + metric layout)
  render(nowT);
  window.__desk.ready = true;
  document.documentElement.dataset.ready = '1';
}
if (document.fonts && document.fonts.ready) {
  boot();
} else {
  window.__desk.ready = true;
  document.documentElement.dataset.ready = '1';
}

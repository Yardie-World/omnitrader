/**
 * WebGL centrepiece for the Autonomous Desk 3D reel.
 *
 * World mapping: at z = 0, 1 world unit == 100 artboard pixels (1080x1350).
 * The sculpture group is anchored on the stage slot of the DOM layout so the
 * DOM glass cards, the WebGL deck and the glow sprites all share one frame.
 */
import * as THREE from 'three';
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js';
import { clamp, fract, easeInOut, mulberry32, lerp } from './data.js';

export const ART_W = 1080;
export const ART_H = 1350;
const FOV = 30;
const CAM_Z = ART_H / 100 / (2 * Math.tan(THREE.MathUtils.degToRad(FOV / 2)));
/** Artboard pixel -> world (z=0). */
const wx = (px) => (px - ART_W / 2) / 100;
const wy = (py) => (ART_H / 2 - py) / 100;
/** Stage anchor in artboard px (must match CSS `.stage` + callout positions). */
const ANCHOR = { x: 540, y: 356 };
const STAGE_SCALE = 0.96;

const GOLD = 0xffc66a;
const GOLD_HOT = 0xffdf9e;
const CORAL = 0xff6a45;
const CYAN = 0x74d2ff;

/* ------------------------------------------------------------------ */
/* Procedural textures                                                 */
/* ------------------------------------------------------------------ */

function canvasTex(w, h, draw, opts = {}) {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  const ctx = c.getContext('2d');
  draw(ctx, w, h);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = opts.linear ? THREE.NoColorSpace : THREE.SRGBColorSpace;
  tex.flipY = false;
  tex.needsUpdate = true;
  if (opts.clamp) {
    tex.wrapS = THREE.ClampToEdgeWrapping;
    tex.wrapT = THREE.ClampToEdgeWrapping;
  }
  return tex;
}

function makeGlowTexture() {
  return canvasTex(256, 256, (ctx, w) => {
    const c = w / 2;
    const g = ctx.createRadialGradient(c, c, 0, c, c, c);
    g.addColorStop(0, 'rgba(255,255,255,1)');
    g.addColorStop(0.1, 'rgba(255,255,255,0.9)');
    g.addColorStop(0.24, 'rgba(255,255,255,0.44)');
    g.addColorStop(0.48, 'rgba(255,255,255,0.13)');
    g.addColorStop(0.75, 'rgba(255,255,255,0.03)');
    g.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, w);
  }, { clamp: true });
}

function makeFlareTexture() {
  return canvasTex(256, 256, (ctx, w) => {
    const c = w / 2;
    const g = ctx.createRadialGradient(c, c, 0, c, c, c);
    g.addColorStop(0, 'rgba(255,255,255,0.95)');
    g.addColorStop(0.1, 'rgba(255,255,255,0.55)');
    g.addColorStop(0.34, 'rgba(255,255,255,0.1)');
    g.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, w);
    const spike = (horizontal, len, thick) => {
      ctx.save();
      ctx.translate(c, c);
      if (!horizontal) ctx.rotate(Math.PI / 2);
      const lg = ctx.createLinearGradient(-len, 0, len, 0);
      lg.addColorStop(0, 'rgba(255,255,255,0)');
      lg.addColorStop(0.5, 'rgba(255,255,255,0.85)');
      lg.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = lg;
      ctx.beginPath();
      ctx.moveTo(-len, 0);
      ctx.quadraticCurveTo(0, -thick, len, 0);
      ctx.quadraticCurveTo(0, thick, -len, 0);
      ctx.fill();
      ctx.restore();
    };
    spike(true, 124, 3.2);
    spike(false, 124, 3.2);
    spike(true, 60, 6.5);
    spike(false, 60, 6.5);
  }, { clamp: true });
}

function makeRingTexture() {
  return canvasTex(256, 256, (ctx, w) => {
    const c = w / 2;
    ctx.strokeStyle = 'rgba(255,255,255,0.9)';
    ctx.lineWidth = 2.5;
    ctx.shadowColor = 'rgba(255,255,255,0.9)';
    ctx.shadowBlur = 12;
    ctx.beginPath();
    ctx.arc(c, c, 100, 0, Math.PI * 2);
    ctx.stroke();
    ctx.lineWidth = 1;
    ctx.globalAlpha = 0.55;
    ctx.setLineDash([3, 8]);
    ctx.beginPath();
    ctx.arc(c, c, 86, 0, Math.PI * 2);
    ctx.stroke();
  }, { clamp: true });
}

/** Equirectangular studio lights so the PBR gold + glass get rich reflections. */
function makeEnvTexture() {
  return canvasTex(1024, 512, (ctx, w, h) => {
    const base = ctx.createLinearGradient(0, 0, 0, h);
    base.addColorStop(0, '#0a1020');
    base.addColorStop(0.45, '#05070d');
    base.addColorStop(1, '#020307');
    ctx.fillStyle = base;
    ctx.fillRect(0, 0, w, h);

    const blob = (x, y, r, rgb, a) => {
      const g = ctx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, `rgba(${rgb},${a})`);
      g.addColorStop(0.5, `rgba(${rgb},${a * 0.42})`);
      g.addColorStop(1, `rgba(${rgb},0)`);
      ctx.fillStyle = g;
      ctx.fillRect(x - r, y - r, r * 2, r * 2);
    };
    // warm key softbox (upper-left front of the reflection sphere)
    blob(170, 140, 230, '255,186,96', 1.0);
    blob(120, 120, 90, '255,255,255', 1.0);
    // crisp white strip softbox (creates the long highlight on the core)
    blob(520, 70, 130, '255,255,255', 1.0);
    // cool rim light
    blob(800, 150, 200, '96,150,255', 0.8);
    blob(880, 120, 70, '210,235,255', 0.9);
    // coral bounce near the horizon
    blob(330, 300, 190, '255,96,60', 0.55);
    blob(700, 330, 170, '255,150,70', 0.5);
    blob(940, 330, 150, '80,200,255', 0.35);
    // horizon light bar
    const strip = ctx.createLinearGradient(0, 216, 0, 252);
    strip.addColorStop(0, 'rgba(255,255,255,0)');
    strip.addColorStop(0.45, 'rgba(255,240,215,0.85)');
    strip.addColorStop(0.55, 'rgba(255,220,170,0.85)');
    strip.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = strip;
    ctx.fillRect(0, 214, w, 42);
    // low fill so the underside of the metal is not pure black
    const low = ctx.createLinearGradient(0, 380, 0, h);
    low.addColorStop(0, 'rgba(40,60,110,0)');
    low.addColorStop(1, 'rgba(40,60,110,0.35)');
    ctx.fillStyle = low;
    ctx.fillRect(0, 380, w, h - 380);
  });
}

/** Background plate (rendered at exactly 1:1 artboard px at z = -6). */
function makeBackgroundTexture() {
  return canvasTex(ART_W, ART_H, (ctx, w, h) => {
    const base = ctx.createLinearGradient(0, 0, 0, h);
    base.addColorStop(0, '#070b14');
    base.addColorStop(0.45, '#05070d');
    base.addColorStop(1, '#03050a');
    ctx.fillStyle = base;
    ctx.fillRect(0, 0, w, h);

    const glow = (x, y, r, rgb, a) => {
      const g = ctx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, `rgba(${rgb},${a})`);
      g.addColorStop(0.45, `rgba(${rgb},${a * 0.45})`);
      g.addColorStop(1, `rgba(${rgb},0)`);
      ctx.fillStyle = g;
      ctx.fillRect(x - r, y - r, r * 2, r * 2);
    };
    // cool wash top-left
    glow(90, 120, 620, '46,110,255', 0.075);
    // warm stage furnace behind the core
    glow(ANCHOR.x, ANCHOR.y + 10, 470, '255,132,54', 0.075);
    glow(ANCHOR.x - 230, ANCHOR.y, 220, '255,86,56', 0.045);
    glow(ANCHOR.x + 235, ANCHOR.y, 250, '255,176,72', 0.065);
    // faint lower bounce
    glow(540, 1330, 700, '28,64,150', 0.09);
    glow(1010, 820, 420, '36,110,160', 0.05);

    // dot matrix
    ctx.fillStyle = 'rgba(170,190,230,0.075)';
    for (let y = 24; y < h; y += 30) {
      for (let x = 24; x < w; x += 30) {
        ctx.beginPath();
        ctx.arc(x, y, 1.05, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    // sparse crosshair marks
    ctx.strokeStyle = 'rgba(255,255,255,0.07)';
    ctx.lineWidth = 1;
    for (let y = 60; y < h; y += 150) {
      for (let x = 60; x < w; x += 150) {
        ctx.beginPath();
        ctx.moveTo(x - 5, y);
        ctx.lineTo(x + 5, y);
        ctx.moveTo(x, y - 5);
        ctx.lineTo(x, y + 5);
        ctx.stroke();
      }
    }

    // concentric holo arcs behind the stage
    ctx.save();
    ctx.translate(ANCHOR.x, ANCHOR.y);
    for (const [r, a, lw, dash] of [[330, 0.05, 1, null], [420, 0.028, 1, [2, 10]]]) {
      ctx.strokeStyle = `rgba(255,210,150,${a})`;
      ctx.lineWidth = lw;
      if (dash) ctx.setLineDash(dash);
      ctx.beginPath();
      ctx.arc(0, 0, r, 0, Math.PI * 2);
      ctx.stroke();
      if (dash) ctx.setLineDash([]);
    }
    ctx.restore();

    // vignette
    const vg = ctx.createRadialGradient(w / 2, h * 0.46, h * 0.24, w / 2, h * 0.5, h * 0.78);
    vg.addColorStop(0, 'rgba(0,0,0,0)');
    vg.addColorStop(0.72, 'rgba(0,0,0,0.26)');
    vg.addColorStop(1, 'rgba(0,0,0,0.72)');
    ctx.fillStyle = vg;
    ctx.fillRect(0, 0, w, h);

    // top / bottom fades for the toolbars
    const top = ctx.createLinearGradient(0, 0, 0, 120);
    top.addColorStop(0, 'rgba(2,4,8,0.55)');
    top.addColorStop(1, 'rgba(2,4,8,0)');
    ctx.fillStyle = top;
    ctx.fillRect(0, 0, w, 120);
    const bot = ctx.createLinearGradient(0, h - 160, 0, h);
    bot.addColorStop(0, 'rgba(1,2,5,0)');
    bot.addColorStop(1, 'rgba(1,2,5,0.75)');
    ctx.fillStyle = bot;
    ctx.fillRect(0, h - 160, w, 160);
  }, { clamp: true });
}

/** Radial tick decal for the holo deck (1024px == 7.2 world units). */
function makeDeckDecalTexture() {
  const PX = 1024 / 7.2; // px per world unit
  return canvasTex(1024, 1024, (ctx) => {
    const c = 512;
    ctx.translate(c, c);
    const ring = (r, lw, alpha, dash = null, color = '255,205,130') => {
      ctx.strokeStyle = `rgba(${color},${alpha})`;
      ctx.lineWidth = lw;
      ctx.shadowColor = `rgba(${color},${alpha})`;
      ctx.shadowBlur = lw * 3;
      if (dash) ctx.setLineDash(dash);
      ctx.beginPath();
      ctx.arc(0, 0, r * PX, 0, Math.PI * 2);
      ctx.stroke();
      if (dash) ctx.setLineDash([]);
      ctx.shadowBlur = 0;
    };
    // soft inner fill glow
    const g = ctx.createRadialGradient(0, 0, 0, 0, 0, 512);
    g.addColorStop(0, 'rgba(255,170,80,0.12)');
    g.addColorStop(0.55, 'rgba(255,150,70,0.05)');
    g.addColorStop(1, 'rgba(255,150,70,0)');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(0, 0, 512, 0, Math.PI * 2);
    ctx.fill();

    ring(3.52, 3.2, 0.85);
    ring(3.4, 1.1, 0.5);
    ring(2.62, 1.2, 0.26);
    ring(2.12, 2.2, 0.42, [22, 12]);
    ring(1.5, 1.2, 0.24);
    ring(0.86, 1.8, 0.34, null, '255,120,80');

    // outer tick marks
    for (let i = 0; i < 108; i++) {
      const a = (i / 108) * Math.PI * 2;
      const major = i % 9 === 0;
      const r0 = (major ? 3.0 : 3.12) * PX;
      const r1 = 3.38 * PX;
      ctx.strokeStyle = `rgba(255,212,142,${major ? 0.8 : 0.42})`;
      ctx.lineWidth = major ? 3 : 1.6;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * r0, Math.sin(a) * r0);
      ctx.lineTo(Math.cos(a) * r1, Math.sin(a) * r1);
      ctx.stroke();
    }
    // segmented arcs
    for (let i = 0; i < 6; i++) {
      const a0 = (i / 6) * Math.PI * 2 + 0.12;
      const a1 = a0 + 0.72;
      ctx.strokeStyle = i === 3 ? 'rgba(255,120,86,0.62)' : 'rgba(255,205,130,0.5)';
      ctx.lineWidth = 6;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.arc(0, 0, 2.86 * PX, a0, a1);
      ctx.stroke();
      ctx.lineCap = 'butt';
    }
    // radial spokes
    ctx.strokeStyle = 'rgba(255,220,170,0.12)';
    ctx.lineWidth = 1.2;
    for (let i = 0; i < 24; i++) {
      const a = (i / 24) * Math.PI * 2;
      ctx.beginPath();
      ctx.moveTo(Math.cos(a) * 2.12 * PX, Math.sin(a) * 2.12 * PX);
      ctx.lineTo(Math.cos(a) * 2.62 * PX, Math.sin(a) * 2.62 * PX);
      ctx.stroke();
    }
  }, { clamp: true });
}

function makeBeamTexture() {
  return canvasTex(64, 256, (ctx, w, h) => {
    const g = ctx.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, 'rgba(255,255,255,0)');
    g.addColorStop(0.45, 'rgba(255,255,255,0.55)');
    g.addColorStop(0.8, 'rgba(255,255,255,0.2)');
    g.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    const side = ctx.createLinearGradient(0, 0, w, 0);
    side.addColorStop(0, 'rgba(0,0,0,1)');
    side.addColorStop(0.35, 'rgba(0,0,0,0)');
    side.addColorStop(0.65, 'rgba(0,0,0,0)');
    side.addColorStop(1, 'rgba(0,0,0,1)');
    ctx.globalCompositeOperation = 'destination-out';
    ctx.fillStyle = side;
    ctx.fillRect(0, 0, w, h);
  }, { clamp: true });
}

/* ------------------------------------------------------------------ */
/* Scene                                                               */
/* ------------------------------------------------------------------ */

export function createScene(canvas) {
  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: false,
    powerPreference: 'high-performance',
    preserveDrawingBuffer: true,
  });
  renderer.setPixelRatio(1);
  renderer.setSize(ART_W, ART_H, false);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.0;
  renderer.setClearColor(0x04060b, 1);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(FOV, ART_W / ART_H, 0.1, 80);
  camera.position.set(0, 0, CAM_Z);
  camera.lookAt(0, 0, 0);

  /* ---------- textures ---------- */
  const texGlow = makeGlowTexture();
  const texFlare = makeFlareTexture();
  const texRing = makeRingTexture();
  const texBeam = makeBeamTexture();

  /* ---------- environment ---------- */
  const pmrem = new THREE.PMREMGenerator(renderer);
  const envSrc = makeEnvTexture();
  envSrc.mapping = THREE.EquirectangularReflectionMapping;
  const envRT = pmrem.fromEquirectangular(envSrc);
  scene.environment = envRT.texture;
  if ('environmentIntensity' in scene) scene.environmentIntensity = 0.95;
  envSrc.dispose();
  pmrem.dispose();

  /* ---------- background ---------- */
  const bgDist = CAM_Z + 6;
  const bgH = 2 * bgDist * Math.tan(THREE.MathUtils.degToRad(FOV / 2));
  const bgW = bgH * (ART_W / ART_H);
  const bgMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(bgW, bgH),
    new THREE.MeshBasicMaterial({ map: makeBackgroundTexture(), depthWrite: false, toneMapped: false })
  );
  bgMesh.position.set(0, 0, -6);
  bgMesh.renderOrder = -100;
  scene.add(bgMesh);

  /* ---------- lights ---------- */
  scene.add(new THREE.HemisphereLight(0xffe4c8, 0x0a1224, 0.36));
  const keyLight = new THREE.DirectionalLight(0xffd9b4, 1.7);
  keyLight.position.set(-5, 7, 9);
  scene.add(keyLight);
  const rimLight = new THREE.DirectionalLight(0x79b2ff, 1.05);
  rimLight.position.set(6, 3, 4);
  scene.add(rimLight);
  const warmBack = new THREE.DirectionalLight(0xff9a4d, 0.5);
  warmBack.position.set(2, -2, -6);
  scene.add(warmBack);

  /* ---------- helpers ---------- */
  const additive = (color, opacity, map = null, extra = {}) =>
    new THREE.MeshBasicMaterial({
      color,
      map,
      transparent: true,
      opacity,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
      ...extra,
    });

  function sprite(parent, texture, color, sx, sy, opacity, x = 0, y = 0, z = 0) {
    const mat = new THREE.SpriteMaterial({
      map: texture,
      color,
      transparent: true,
      opacity,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      toneMapped: false,
    });
    const s = new THREE.Sprite(mat);
    s.scale.set(sx, sy, 1);
    s.position.set(x, y, z);
    parent.add(s);
    return s;
  }

  /* ---------- root group anchored on the stage slot ---------- */
  const root = new THREE.Group();
  root.position.set(wx(ANCHOR.x), wy(ANCHOR.y), 0);
  root.scale.setScalar(STAGE_SCALE);
  scene.add(root);

  /* ---------- deep holo arcs ---------- */
  const arcs = new THREE.Group();
  root.add(arcs);
  const arc1 = new THREE.Mesh(new THREE.TorusGeometry(3.9, 0.005, 5, 220, Math.PI * 0.56), additive(GOLD, 0.14));
  arc1.rotation.set(0.28, 0, 0.42);
  arc1.position.set(0, 0.12, -1.9);
  arcs.add(arc1);
  const arc2 = new THREE.Mesh(new THREE.TorusGeometry(4.35, 0.004, 5, 240, Math.PI * 0.4), additive(0x8fd4ff, 0.09));
  arc2.rotation.set(-0.22, 0.1, -1.25);
  arc2.position.set(0, 0.2, -2.3);
  arcs.add(arc2);
  const arc3 = new THREE.Mesh(new THREE.TorusGeometry(3.3, 0.0035, 5, 200, Math.PI * 0.3), additive(GOLD_HOT, 0.1));
  arc3.rotation.set(0.5, 0, 2.1);
  arc3.position.set(0, 0.0, -1.5);
  arcs.add(arc3);

  /* ---------- holo deck ---------- */
  const deck = new THREE.Group();
  deck.position.set(0, -1.08, -0.05);
  deck.rotation.x = -1.02;
  root.add(deck);

  const deckPlate = new THREE.Mesh(
    new THREE.CircleGeometry(3.5, 96),
    new THREE.MeshStandardMaterial({
      color: 0x070b14, metalness: 0.92, roughness: 0.2, envMapIntensity: 0.85,
      transparent: true, opacity: 0.94,
    })
  );
  deck.add(deckPlate);

  const deckRingMat = new THREE.MeshBasicMaterial({
    color: GOLD, transparent: true, opacity: 0.85, blending: THREE.AdditiveBlending,
    depthWrite: false, side: THREE.DoubleSide, toneMapped: false,
  });
  const deckRim = new THREE.Mesh(new THREE.RingGeometry(3.48, 3.53, 128), deckRingMat);
  deckRim.position.z = 0.006;
  deck.add(deckRim);

  const deckGlowMap = canvasTex(256, 256, (ctx, w) => {
    const c = w / 2;
    const g = ctx.createRadialGradient(c, c, 0, c, c, c);
    g.addColorStop(0, 'rgba(255,255,255,0.6)');
    g.addColorStop(0.35, 'rgba(255,255,255,0.24)');
    g.addColorStop(0.7, 'rgba(255,255,255,0.06)');
    g.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, w);
  }, { clamp: true });
  const deckGlow = new THREE.Mesh(new THREE.CircleGeometry(3.4, 64), additive(0xff9a45, 0.22, deckGlowMap));
  deckGlow.position.z = 0.004;
  deck.add(deckGlow);

  const decalA = new THREE.Mesh(new THREE.CircleGeometry(3.6, 96), additive(0xffffff, 1.0, makeDeckDecalTexture()));
  decalA.position.z = 0.012;
  deck.add(decalA);
  const decalB = new THREE.Mesh(new THREE.CircleGeometry(3.6, 96), additive(0xffffff, 0.5, decalA.material.map));
  decalB.position.z = 0.016;
  deck.add(decalB);

  /* ---------- neural lattice ---------- */
  const lattice = new THREE.Group();
  lattice.position.set(0, 0.02, -0.12);
  root.add(lattice);

  const N = 62;
  const lrng = mulberry32(20261225);
  const nodes = [];
  for (let i = 0; i < N; i++) {
    // Fibonacci sphere for an even, designed-feeling spread, pulled inward
    // at varying radii so the cluster has real depth instead of a hollow shell.
    const y0 = 1 - ((i + 0.5) / N) * 2;
    const r0 = Math.sqrt(Math.max(0, 1 - y0 * y0));
    const th = i * 2.399963229728653;
    const shell = 0.58 + lrng() * 0.5;
    let x = Math.cos(th) * r0 * 1.72 * shell + (lrng() - 0.5) * 0.14;
    let y = y0 * 0.76 * shell + (lrng() - 0.5) * 0.16;
    let z = Math.sin(th) * r0 * 0.68 * shell + (lrng() - 0.5) * 0.2 - 0.18;
    y += 0.1 * Math.cos(x * 1.25) + 0.03;
    nodes.push({ p: new THREE.Vector3(x, y, z), r: shell });
  }

  // colours + sizes
  const palWarm = [0xffd9a0, 0xffc978, 0xffe9c9, 0xffbf70];
  const palCyan = [0x7fd7ff, 0x66c6ff];
  const palCoral = [0xff8a66, 0xff7355];
  nodes.forEach((n, i) => {
    const r = lrng();
    let hex;
    if (n.p.x < -0.5 && r < 0.34) hex = palCoral[Math.floor(lrng() * 2)];
    else if (n.p.x > 0.5 && r < 0.3) hex = palCyan[Math.floor(lrng() * 2)];
    else if (r > 0.9) hex = palCyan[Math.floor(lrng() * 2)];
    else hex = palWarm[Math.floor(lrng() * palWarm.length)];
    n.hex = hex;
    n.color = new THREE.Color(hex);
    n.size = i % 11 === 0 ? 1.5 + lrng() * 0.35 : 0.62 + lrng() * 0.55;
    n.hub = i % 11 === 0;
    n.phase = lrng() * Math.PI * 2;
    n.speed = 0.7 + lrng() * 1.9;
  });

  // node cores
  const coreGeo = new THREE.IcosahedronGeometry(0.05, 1);
  const coreMat = new THREE.MeshBasicMaterial({ color: 0xffffff, toneMapped: false });
  const cores = new THREE.InstancedMesh(coreGeo, coreMat, N);
  const dummy = new THREE.Object3D();
  nodes.forEach((n, i) => {
    dummy.position.copy(n.p);
    dummy.rotation.set(lrng() * 6, lrng() * 6, 0);
    dummy.scale.setScalar(n.size);
    dummy.updateMatrix();
    cores.setMatrixAt(i, dummy.matrix);
    const c = n.color.clone().lerp(new THREE.Color(0xffffff), 0.3).multiplyScalar(n.hub ? 1.6 : 1.15);
    cores.setColorAt(i, c);
    // halo sprite
    n.halo = sprite(
      lattice, n.hub ? texFlare : texGlow, n.hex,
      n.hub ? 1.15 : 0.5 * n.size + 0.12, n.hub ? 1.15 : 0.5 * n.size + 0.12,
      n.hub ? 0.34 : 0.2, n.p.x, n.p.y, n.p.z
    );
    n.haloBase = n.halo.material.opacity;
  });
  cores.instanceMatrix.needsUpdate = true;
  if (cores.instanceColor) cores.instanceColor.needsUpdate = true;
  lattice.add(cores);

  // edges (k-nearest neighbours)
  const edgeSet = new Set();
  const edges = [];
  for (let i = 0; i < N; i++) {
    const cand = [];
    for (let j = 0; j < N; j++) {
      if (i === j) continue;
      cand.push([nodes[i].p.distanceToSquared(nodes[j].p), j]);
    }
    cand.sort((a, b) => a[0] - b[0]);
    const k = i % 5 === 0 ? 4 : 3;
    for (let m = 0; m < k; m++) {
      const j = cand[m][1];
      const a = Math.min(i, j);
      const b = Math.max(i, j);
      const key = a * 1000 + b;
      if (edgeSet.has(key)) continue;
      edgeSet.add(key);
      edges.push([a, b]);
    }
  }
  // a few long bridges for visual rhythm
  for (const [a, b] of [[2, 39], [7, 44], [14, 52], [21, 58], [31, 4], [40, 12], [49, 24]]) {
    const key = Math.min(a, b) * 1000 + Math.max(a, b);
    if (!edgeSet.has(key)) {
      edgeSet.add(key);
      edges.push([a, b]);
    }
  }
  const edgePos = new Float32Array(edges.length * 6);
  const edgeCol = new Float32Array(edges.length * 6);
  edges.forEach(([a, b], i) => {
    const pa = nodes[a].p;
    const pb = nodes[b].p;
    edgePos.set([pa.x, pa.y, pa.z, pb.x, pb.y, pb.z], i * 6);
    edgeCol.set([
      nodes[a].color.r * 0.85, nodes[a].color.g * 0.85, nodes[a].color.b * 0.85,
      nodes[b].color.r * 0.85, nodes[b].color.g * 0.85, nodes[b].color.b * 0.85,
    ], i * 6);
  });
  const edgeGeo = new THREE.BufferGeometry();
  edgeGeo.setAttribute('position', new THREE.BufferAttribute(edgePos, 3));
  edgeGeo.setAttribute('color', new THREE.BufferAttribute(edgeCol, 3));
  const edgeMat = new THREE.LineBasicMaterial({
    vertexColors: true, transparent: true, opacity: 0.34,
    blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false,
  });
  lattice.add(new THREE.LineSegments(edgeGeo, edgeMat));

  // pulses travelling along lattice edges
  const pulses = [];
  const prng = mulberry32(555);
  for (let i = 0; i < 34; i++) {
    const e = edges[Math.floor(prng() * edges.length)];
    const hex = nodes[e[0]].color.getHex();
    const s = sprite(lattice, texGlow, hex, 0.26, 0.26, 0.9, 0, 0, 0);
    pulses.push({
      sprite: s, a: nodes[e[0]].p, b: nodes[e[1]].p,
      phase: prng(), speed: 0.34 + prng() * 0.55,
      size: 0.16 + prng() * 0.14, hex,
    });
  }

  // lattice orbit rings
  const orbitA = new THREE.Group();
  orbitA.rotation.set(1.08, 0.12, 0.2);
  lattice.add(orbitA);
  const ringA = new THREE.Mesh(new THREE.TorusGeometry(1, 0.0045, 6, 200), additive(GOLD_HOT, 0.42));
  ringA.scale.set(1.86, 0.68, 1);
  orbitA.add(ringA);
  const orbitB = new THREE.Group();
  orbitB.rotation.set(-1.12, 0.3, -0.5);
  lattice.add(orbitB);
  const ringB = new THREE.Mesh(new THREE.TorusGeometry(1, 0.004, 6, 200), additive(CYAN, 0.28));
  ringB.scale.set(1.98, 0.52, 1);
  orbitB.add(ringB);

  /* ---------- risk gate ---------- */
  const risk = new THREE.Group();
  risk.position.set(-2.35, 0.0, 0.5);
  root.add(risk);

  const riskBigGlow = sprite(risk, texGlow, CORAL, 2.9, 2.9, 0.17, 0, 0, -0.3);
  const riskRingTex = sprite(risk, texRing, 0xff7a55, 2.3, 2.3, 0.26, 0, 0, -0.12);
  const riskCoreGlow = sprite(risk, texFlare, 0xff9a70, 1.3, 1.3, 0.2, 0, 0, -0.08);

  const riskRingMesh = new THREE.Group();
  risk.add(riskRingMesh);
  const coralSolid = additive(0xff6f4d, 1.0, null, { blending: THREE.NormalBlending });
  const coralSoft = additive(0xff8f6e, 0.62);
  const ring1 = new THREE.Mesh(new THREE.TorusGeometry(0.6, 0.024, 20, 128), coralSolid);
  ring1.renderOrder = 4;
  riskRingMesh.add(ring1);
  const ring1b = new THREE.Mesh(new THREE.TorusGeometry(0.675, 0.006, 10, 128), coralSoft);
  riskRingMesh.add(ring1b);

  const tickGroup = new THREE.Group();
  risk.add(tickGroup);
  const tickGeoLong = new THREE.BoxGeometry(0.016, 0.07, 0.016);
  const tickGeoShort = new THREE.BoxGeometry(0.012, 0.036, 0.012);
  const tickMat = new THREE.MeshBasicMaterial({ color: 0xff9273, toneMapped: false });
  for (let i = 0; i < 48; i++) {
    const a = (i / 48) * Math.PI * 2;
    const major = i % 6 === 0;
    const m = new THREE.Mesh(major ? tickGeoLong : tickGeoShort, tickMat);
    const r = major ? 0.82 : 0.79;
    m.position.set(Math.cos(a) * r, Math.sin(a) * r, 0);
    m.rotation.z = a - Math.PI / 2;
    tickGroup.add(m);
  }

  // shield with a check mark (extruded glyph) — the guardrail seat
  const shieldGroup = new THREE.Group();
  riskRingMesh.add(shieldGroup);
  const shieldShape = new THREE.Shape();
  shieldShape.moveTo(-0.225, 0.275);
  shieldShape.lineTo(0.225, 0.275);
  shieldShape.lineTo(0.225, 0.02);
  shieldShape.quadraticCurveTo(0.225, -0.195, 0, -0.315);
  shieldShape.quadraticCurveTo(-0.225, -0.195, -0.225, 0.02);
  shieldShape.closePath();
  const shieldHole = new THREE.Path();
  shieldHole.moveTo(-0.14, 0.19);
  shieldHole.lineTo(0.14, 0.19);
  shieldHole.lineTo(0.14, 0.03);
  shieldHole.quadraticCurveTo(0.14, -0.11, 0, -0.205);
  shieldHole.quadraticCurveTo(-0.14, -0.11, -0.14, 0.03);
  shieldHole.closePath();
  shieldShape.holes.push(shieldHole);
  const shieldGeo = new THREE.ExtrudeGeometry(shieldShape, { depth: 0.05, bevelEnabled: false, curveSegments: 12 });
  const shieldMat = new THREE.MeshBasicMaterial({ color: 0xffc2a2, toneMapped: false });
  const shieldMesh = new THREE.Mesh(shieldGeo, shieldMat);
  shieldMesh.position.set(0, 0.02, 0.03);
  shieldGroup.add(shieldMesh);
  const checkStroke = (len, x, y, rz) => {
    const m = new THREE.Mesh(new THREE.CapsuleGeometry(0.022, len, 4, 12), shieldMat);
    m.position.set(x, y, 0.095);
    m.rotation.z = rz;
    shieldGroup.add(m);
  };
  checkStroke(0.07, -0.043, -0.004, -2.33);
  checkStroke(0.11, 0.047, 0.016, -0.67);

  /* ---------- executor core ---------- */
  const exec = new THREE.Group();
  exec.position.set(2.35, 0.0, 0.68);
  root.add(exec);

  const execBigGlow = sprite(exec, texGlow, 0xffa23d, 3.2, 3.2, 0.16, 0, 0, -0.5);
  const execBeam = sprite(exec, texBeam, 0xffb44f, 0.5, 3.0, 0.13, 0, 0.8, -0.55);
  const execMidGlow = sprite(exec, texGlow, 0xffc978, 1.55, 1.55, 0.2, 0, 0, -0.2);
  const execFlare = sprite(exec, texFlare, GOLD_HOT, 1.5, 1.5, 0.24, 0, 0, 0.05);

  const goldMat = new THREE.MeshStandardMaterial({
    color: 0xffc45c, metalness: 1.0, roughness: 0.17, flatShading: true,
    emissive: 0xff7a12, emissiveIntensity: 0.2, envMapIntensity: 1.7,
  });
  // faceted "omni-core": an icosahedral gold engine inside the glass shell
  const omniCore = new THREE.Mesh(new THREE.IcosahedronGeometry(0.46, 1), goldMat);
  omniCore.add(new THREE.LineSegments(
    new THREE.EdgesGeometry(omniCore.geometry),
    additive(0xffe8b6, 0.5)
  ));
  exec.add(omniCore);
  const coreRing = new THREE.Mesh(new THREE.TorusGeometry(0.57, 0.011, 8, 120), additive(0xffd88f, 0.85));
  coreRing.rotation.x = 1.1;
  exec.add(coreRing);

  const glassMat = new THREE.MeshPhysicalMaterial({
    color: 0xa9d8ff, metalness: 0.0, roughness: 0.03,
    transparent: true, opacity: 0.1, envMapIntensity: 2.6,
    clearcoat: 1, clearcoatRoughness: 0.04, depthWrite: false,
  });
  const shell = new THREE.Mesh(new THREE.SphereGeometry(0.58, 48, 32), glassMat);
  shell.renderOrder = 6;
  exec.add(shell);

  const ringGold = new THREE.Mesh(new THREE.TorusGeometry(0.8, 0.0075, 8, 180), additive(0xffd68a, 0.95));
  const ringGold2 = new THREE.Mesh(new THREE.TorusGeometry(0.93, 0.005, 8, 180), additive(0xffcf7e, 0.55));
  const ringGold3 = new THREE.Mesh(new THREE.TorusGeometry(1.05, 0.0038, 8, 180), additive(0xffc06a, 0.3));
  exec.add(ringGold, ringGold2, ringGold3);

  // orbiting beads
  const beads = [];
  const brng = mulberry32(777);
  for (let i = 0; i < 9; i++) {
    const b = sprite(exec, texGlow, i % 3 === 0 ? 0x9fe0ff : GOLD_HOT, 0.3, 0.3, 0.9, 0, 0, 0);
    beads.push({
      sprite: b, r: 0.82 + brng() * 0.3, phase: brng() * Math.PI * 2,
      speed: 0.5 + brng() * 0.7, yAmp: 0.25 + brng() * 0.5, tilt: brng() * Math.PI,
      size: 0.14 + brng() * 0.16, hex: i % 3 === 0 ? 0x9fe0ff : GOLD_HOT,
    });
  }

  // point lights for real specular/emissive interaction
  const execLight = new THREE.PointLight(0xffb256, 7, 6, 2);
  execLight.position.set(2.35, 0.25, 1.7);
  root.add(execLight);
  const riskLight = new THREE.PointLight(0xff5a3a, 2.4, 4.5, 2);
  riskLight.position.set(-2.35, 0.05, 1.35);
  root.add(riskLight);

  /* ---------- connector beams + packets ---------- */
  const connectors = [];
  function addConnector(from, to, ctrl1, ctrl2, color, opacity = 0.42, packets = 2) {
    const curve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(...from), new THREE.Vector3(...ctrl1),
      new THREE.Vector3(...ctrl2), new THREE.Vector3(...to),
    ]);
    const tube = new THREE.Mesh(new THREE.TubeGeometry(curve, 32, 0.0065, 5, false), additive(color, opacity));
    root.add(tube);
    connectors.push({ curve, tube });
    const crng = mulberry32(900 + connectors.length * 37);
    for (let i = 0; i < packets; i++) {
      const s = sprite(root, texGlow, color, 0.24, 0.24, 0.9, 0, 0, 0);
      pulses.push({
        curve, sprite: s, phase: crng(), speed: 0.4 + crng() * 0.3,
        size: 0.2 + crng() * 0.1, hex: color, isCurve: true,
      });
    }
  }
  addConnector([-1.76, 0.0, 0.46], [-1.42, 0.08, -0.08], [-1.64, 0.16, 0.3], [-1.52, 0.14, 0.08], 0xff8a63, 0.5, 2);
  addConnector([1.42, 0.02, -0.08], [1.78, 0.0, 0.5], [1.54, -0.06, 0.12], [1.66, -0.04, 0.34], 0xffc66a, 0.55, 3);
  addConnector([1.36, 0.26, -0.1], [1.74, 0.3, 0.52], [1.5, 0.34, 0.14], [1.64, 0.36, 0.36], 0xffc66a, 0.3, 1);

  /* ---------- embers / rising motes ---------- */
  const embers = [];
  const erng = mulberry32(1313);
  for (let i = 0; i < 30; i++) {
    const warm = erng() > 0.25;
    const s = sprite(root, texGlow, warm ? GOLD_HOT : 0x8fd8ff, 0.2, 0.2, 0.5, 0, 0, 0);
    embers.push({
      sprite: s, x: (erng() - 0.5) * 5.6, z: -1.2 + erng() * 1.6,
      phase: erng(), speed: 0.035 + erng() * 0.06, sway: 0.1 + erng() * 0.25,
      swayPhase: erng() * 6.28, size: 0.08 + erng() * 0.16,
    });
  }

  /* ---------- stage dust ---------- */
  const dustCount = 110;
  const dPos = new Float32Array(dustCount * 3);
  const dCol = new Float32Array(dustCount * 3);
  const drng = mulberry32(4242);
  for (let i = 0; i < dustCount; i++) {
    dPos[i * 3] = (drng() - 0.5) * 9.8;
    dPos[i * 3 + 1] = (drng() - 0.5) * 4.2 + 0.2;
    dPos[i * 3 + 2] = -2.4 + drng() * 3.4;
    const warm = drng() > 0.3;
    const c = new THREE.Color(warm ? 0xffd49a : 0x8fd8ff).multiplyScalar(0.55 + drng() * 0.5);
    dCol.set([c.r, c.g, c.b], i * 3);
  }
  const dustGeo = new THREE.BufferGeometry();
  dustGeo.setAttribute('position', new THREE.BufferAttribute(dPos, 3));
  dustGeo.setAttribute('color', new THREE.BufferAttribute(dCol, 3));
  const dustMat = new THREE.PointsMaterial({
    size: 0.22, map: texGlow, vertexColors: true, transparent: true, opacity: 0.55,
    blending: THREE.AdditiveBlending, depthWrite: false, sizeAttenuation: true, toneMapped: false,
  });
  const dust = new THREE.Points(dustGeo, dustMat);
  dust.position.set(0.0, 0.0, 0.0);
  root.add(dust);

  /* ---------- post processing ---------- */
  const composer = new EffectComposer(renderer);
  composer.setPixelRatio(1);
  composer.setSize(ART_W, ART_H);
  composer.addPass(new RenderPass(scene, camera));
  const bloom = new UnrealBloomPass(new THREE.Vector2(ART_W, ART_H), 0.46, 0.5, 0.8);
  composer.addPass(bloom);
  composer.addPass(new OutputPass());

  /* ---------- per-frame update ---------- */
  const tmpV = new THREE.Vector3();

  function update(t, state, pointer = { x: 0, y: 0 }) {
    const lock = state?.lock ?? 48;
    const active = state?.activeAgent ?? 0;
    const riskBoost = active === 1 ? 1 : 0;
    const execBoost = active === 3 ? 1 : 0;
    const scanBoost = active === 0 ? 1 : 0;

    // gentle stage breathing + interactive look
    root.rotation.y = Math.sin(t * 0.33) * 0.04 + pointer.x * 0.055;
    root.rotation.x = Math.cos(t * 0.27) * 0.022 + pointer.y * 0.03;
    root.position.y = wy(ANCHOR.y) + Math.sin(t * 0.6) * 0.012;

    // deck decals counter-rotate
    decalA.rotation.z = t * 0.045;
    decalB.rotation.z = -t * 0.08;
    deckRim.material.opacity = 0.72 + 0.16 * Math.sin(t * 1.7);
    deckGlow.material.opacity = 0.46 + 0.08 * Math.sin(t * 1.3) + 0.08 * execBoost;

    // arcs drift
    arcs.rotation.z = Math.sin(t * 0.12) * 0.08;
    arc1.rotation.z = 0.42 + t * 0.02;
    arc2.rotation.z = -1.25 - t * 0.016;

    // risk gate
    const riskPulse = 1 + 0.03 * Math.sin(t * 4.2);
    riskRingMesh.scale.setScalar(riskPulse);
    shieldGroup.position.y = Math.sin(t * 2.4) * 0.014;
    shieldGroup.rotation.z = Math.sin(t * 0.8) * 0.045;
    tickGroup.rotation.z = t * (0.12 + lock * 0.0055);
    riskRingMesh.rotation.z = Math.sin(t * 0.7) * 0.05;
    riskBigGlow.material.opacity = 0.16 + 0.04 * Math.sin(t * 3.1) + 0.1 * riskBoost;
    riskCoreGlow.material.opacity = 0.2 + 0.06 * Math.sin(t * 4.2 + 0.6) + 0.12 * riskBoost;
    riskRingTex.material.opacity = 0.24 + 0.06 * Math.sin(t * 2.1) + 0.12 * riskBoost;
    riskRingTex.material.rotation = t * 0.1;
    riskLight.intensity = 2.2 + 0.6 * Math.sin(t * 4.2) + 2.2 * riskBoost;

    // router core — faceted engine + gyroscope rings
    omniCore.rotation.set(0.38 + Math.sin(t * 0.4) * 0.2 + t * 0.2, t * 0.36, Math.sin(t * 0.3) * 0.16);
    omniCore.scale.setScalar(1 + 0.025 * Math.sin(t * 2.2) + 0.04 * execBoost);
    coreRing.rotation.set(1.1 + Math.sin(t * 0.6) * 0.25, t * 0.5, t * 0.34);
    ringGold.rotation.set(t * 0.52, Math.sin(t * 0.5) * 0.5 + 0.3, 0.4 + t * 0.2);
    ringGold2.rotation.set(-t * 0.36 + 0.8, t * 0.28, -0.5);
    ringGold3.rotation.set(0.9, -t * 0.24, t * 0.35 + 0.4);
    shell.rotation.y = t * 0.12;
    execBigGlow.material.opacity = 0.15 + 0.03 * Math.sin(t * 2.3) + 0.08 * execBoost;
    execMidGlow.material.opacity = 0.19 + 0.04 * Math.sin(t * 2.9 + 1) + 0.09 * execBoost;
    execFlare.material.opacity = 0.22 + 0.06 * Math.sin(t * 3.3) + 0.1 * execBoost;
    execFlare.material.rotation = t * 0.22;
    execBeam.material.opacity = 0.11 + 0.03 * Math.sin(t * 1.9) + 0.06 * execBoost;
    execLight.intensity = 6.5 + 1.4 * Math.sin(t * 2.9) + 4.5 * execBoost;

    // beads
    for (const b of beads) {
      const a = b.phase + t * b.speed;
      const x = Math.cos(a) * b.r;
      const z = Math.sin(a) * b.r * 0.55;
      const y = Math.sin(a * 1.0 + b.tilt) * b.yAmp * 0.55;
      b.sprite.position.set(x, y, z + 0.05);
      b.sprite.material.opacity = 0.55 + 0.35 * Math.sin(a * 2.0 + 0.5);
      const sc = b.size * (1.0 + 0.35 * execBoost);
      b.sprite.scale.set(sc, sc, 1);
    }

    // lattice
    lattice.rotation.y = Math.sin(t * 0.28) * 0.09;
    lattice.position.y = 0.02 + Math.sin(t * 0.55 + 0.8) * 0.025;
    ringA.rotation.z = t * 0.16;
    ringB.rotation.z = -t * 0.12;
    edgeMat.opacity = 0.3 + 0.05 * Math.sin(t * 1.4) + 0.08 * scanBoost;
    for (const n of nodes) {
      const tw = 0.72 + 0.28 * Math.sin(t * n.speed + n.phase);
      const boost = n.hub ? 1 + 0.25 * scanBoost : 1 + 0.1 * scanBoost;
      n.halo.material.opacity = Math.min(1, n.haloBase * tw * boost);
    }
    for (const p of pulses) {
      const tt = fract(t * p.speed + p.phase);
      const e = easeInOut(tt);
      if (p.isCurve) {
        p.curve.getPoint(e, tmpV);
        p.sprite.position.copy(tmpV);
      } else {
        p.sprite.position.lerpVectors(p.a, p.b, e);
        p.sprite.position.z += 0.02;
      }
      const fade = Math.pow(Math.sin(Math.PI * tt), 0.65);
      p.sprite.material.opacity = 0.18 + 0.62 * fade;
      const sc = p.size * (0.75 + 0.55 * fade) * (1 + 0.25 * scanBoost);
      p.sprite.scale.set(sc, sc, 1);
    }

    // embers
    for (const em of embers) {
      const life = fract(em.phase + t * em.speed);
      const y = -1.12 + life * 2.35;
      em.sprite.position.set(
        em.x + Math.sin(t * 0.7 + em.swayPhase) * em.sway * 0.6,
        y,
        em.z
      );
      const fade = Math.sin(Math.PI * life);
      em.sprite.material.opacity = 0.55 * Math.pow(fade, 1.3);
      const sc = em.size * (0.7 + 0.5 * fade);
      em.sprite.scale.set(sc, sc, 1);
    }

    dustMat.opacity = 0.42 + 0.16 * Math.sin(t * 0.9);
    dust.rotation.y = Math.sin(t * 0.1) * 0.05;

    bloom.strength = 0.42 + 0.05 * scanBoost + 0.05 * execBoost;

    composer.render();
  }

  return { update, renderer };
}

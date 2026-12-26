import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import {
  Pause,
  Play,
  RotateCcw,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import type { BarTime, ChartBar, ChartInterval, ChartOhlcv } from './types';
import { TV, formatBarTime, formatCompact, formatPrice } from './lib/format';
import {
  clamp,
  parseCssColor,
  readThemePalette,
  supportsWebGL,
  useReducedMotion,
  useThemeVersion,
  type RGB,
} from '../../components/fx/three/env';
import {
  createRenderer,
  damp,
  dampVec,
  disposeTree,
  glowTexture,
  roundRectPath,
  studioEnvTexture,
  toColor,
} from '../../components/fx/three/core';

export interface Chart3DHandle {
  screenshot: () => void;
  fitContent: () => void;
}

interface Chart3DViewProps {
  payload: ChartOhlcv;
  precision: number;
  interval: ChartInterval;
  onHoverBar?: (index: number | null) => void;
  registerHandle?: (handle: Chart3DHandle | null) => void;
  onError?: () => void;
}

interface BarMeta {
  bars: ChartBar[];
  xs: number[];
  dx: number;
  priceLevels: { y: number; price: number }[];
  timeTicks: { x: number; label: string }[];
}

interface HoverTooltip {
  idx: number;
  x: number;
  y: number;
}

const FOV = 40;
const MAX_BARS = 120;
const WORLD_WIDTH = 17.4;
const PRICE_HEIGHT = 6;
const FLOOR_Y = -PRICE_HEIGHT / 2 - 0.65;
const VIEW_PRESETS = [
  { name: 'Front', short: 'FRT', az: -0.16, pol: 1.22, distK: 0.98 },
  { name: 'Aerial', short: 'AER', az: 0.24, pol: 0.82, distK: 1.06 },
  { name: 'Low', short: 'LOW', az: -0.36, pol: 1.42, distK: 0.95 },
] as const;

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const MONTHS_FULL = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

function timeToMs(t: BarTime): number {
  if (typeof t === 'number') return t < 1e12 ? t * 1000 : t;
  const parsed = Date.parse(String(t));
  return Number.isFinite(parsed) ? parsed : Date.now();
}

function tickLabel(t: BarTime, interval: ChartInterval): string {
  const d = new Date(timeToMs(t));
  if (interval === '1d' || interval === '1w' || interval === '1M') {
    return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
  }
  return `${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`;
}

function fullTimeLabel(t: BarTime, interval: ChartInterval): string {
  const d = new Date(timeToMs(t));
  const date = `${WEEKDAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS_FULL[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
  if (interval === '1d' || interval === '1w' || interval === '1M') return date;
  return `${date} · ${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')} UTC`;
}

interface TvPalette {
  bg: RGB;
  up: RGB;
  down: RGB;
  accent: RGB;
  purple: RGB;
  text: RGB;
  textDim: RGB;
  border: RGB;
  light: boolean;
}

function readTvPalette(): TvPalette {
  const styles = getComputedStyle(document.documentElement);
  const read = (name: string, fallback: RGB) => parseCssColor(styles.getPropertyValue(name), fallback);
  const base = readThemePalette();
  return {
    bg: read('--tv-bg', [4, 7, 15]),
    up: read('--tv-up', base.accent),
    down: read('--tv-down', base.danger),
    accent: read('--tv-accent', base.info),
    purple: read('--tv-purple', base.purple),
    text: read('--tv-text', base.gray50),
    textDim: read('--tv-text-dim', base.gray400),
    border: read('--tv-border', base.border),
    light: document.documentElement.getAttribute('data-theme') === 'light',
  };
}

function rgbaStr(c: RGB, a: number): string {
  return `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${a.toFixed(3)})`;
}

function tvLightExposure(light: boolean): number {
  // The light palette has a white page behind the chart; pull exposure down so
  // teal/red bodies stay saturated instead of blowing out to pastel.
  return light ? 0.92 : 1.1;
}

function chromeButton(active: boolean, light: boolean) {
  return {
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    height: 24,
    minWidth: 24,
    padding: '0 5px',
    borderRadius: 7,
    border: `1px solid ${active ? TV.accent : TV.border}`,
    background: active ? (light ? 'rgba(2, 132, 199, 0.12)' : 'rgba(56, 189, 248, 0.16)') : 'transparent',
    color: active ? TV.accentText : TV.textDim,
    fontSize: 9,
    fontFamily: 'JetBrains Mono, monospace',
    fontWeight: 700,
    letterSpacing: '0.04em',
  } as const;
}

/**
 * Chart3DView — photorealistic 3D candlestick terrain driven by the same real
 * OHLCV bars as the 2D chart. Real bodies/wicks, volume columns on a glowing
 * grid floor, close-price light ribbon, axis labels, hover crosshair synced
 * with the workspace legend, drag-orbit / wheel-zoom / camera presets and
 * screenshot. Motion pauses off-screen; reduced-motion freezes auto animation.
 */
export default function Chart3DView({
  payload,
  precision,
  interval,
  onHoverBar,
  registerHandle,
  onError,
}: Chart3DViewProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const overlayRef = useRef<HTMLCanvasElement>(null);

  const [ready, setReady] = useState(false);
  const [autoRotate, setAutoRotate] = useState(false);
  const [viewIndex, setViewIndex] = useState(0);
  const [tooltip, setTooltip] = useState<HoverTooltip | null>(null);

  const reducedMotion = useReducedMotion();
  const reducedRef = useRef(reducedMotion);
  reducedRef.current = reducedMotion;
  const themeVersion = useThemeVersion();
  const autoRotateRef = useRef(autoRotate);
  autoRotateRef.current = autoRotate;
  const onHoverBarRef = useRef(onHoverBar);
  onHoverBarRef.current = onHoverBar;
  const registerHandleRef = useRef(registerHandle);
  registerHandleRef.current = registerHandle;
  const errorRef = useRef(onError);
  errorRef.current = onError;
  const dirtyRef = useRef(true);
  const dataRef = useRef({ payload, precision, interval });
  dataRef.current = { payload, precision, interval };

  const apiRef = useRef<{
    setView: (index: number) => void;
    reset: () => void;
    zoomBy: (factor: number) => void;
  } | null>(null);
  const rebuildRef = useRef<((payload: ChartOhlcv) => void) | null>(null);

  const lastBar = payload.bars[payload.bars.length - 1];
  const barsKey = useMemo(() => {
    const first = payload.bars[0];
    return [
      payload.symbol,
      payload.interval,
      payload.bars.length,
      first ? `${first.time}:${first.close}` : '',
      lastBar ? `${lastBar.time}:${lastBar.open}:${lastBar.high}:${lastBar.low}:${lastBar.close}:${lastBar.volume}` : '',
    ].join('|');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [payload.symbol, payload.interval, payload.bars.length, payload.bars[0]?.time, lastBar?.time, lastBar?.open, lastBar?.high, lastBar?.low, lastBar?.close, lastBar?.volume]);

  // ---- scene init (rebuilds on theme change) ----------------------------
  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    const overlay = overlayRef.current;
    if (!wrap || !canvas || !overlay || !supportsWebGL()) {
      errorRef.current?.();
      return;
    }

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = createRenderer(canvas, { alpha: false, antialias: true });
      renderer.toneMappingExposure = tvLightExposure(document.documentElement.getAttribute('data-theme') === 'light');
    } catch {
      errorRef.current?.();
      return;
    }

    const tv = readTvPalette();
    const light = tv.light;
    const bgColor = toColor(tv.bg);
    const upColor = toColor(tv.up);
    const downColor = toColor(tv.down);
    const accentColor = toColor(tv.accent);
    renderer.setClearColor(bgColor, 1);

    const scene = new THREE.Scene();
    scene.background = bgColor;
    scene.environment = studioEnvTexture({ accent: tv.up, info: tv.accent, purple: tv.purple, base: tv.bg, light });
    scene.environmentIntensity = light ? 0.38 : 0.85;

    const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 200);
    const world = new THREE.Group();
    scene.add(world);

    // ---- lighting --------------------------------------------------------
    // Light theme uses lower intensities: the backdrop is white, so extra
    // light only washes out the teal/red bodies.
    scene.add(new THREE.AmbientLight(0xffffff, light ? 0.42 : 0.5));
    const key = new THREE.DirectionalLight(0xffffff, light ? 1.15 : 2.9);
    key.position.set(6, 12, 8);
    scene.add(key);
    const fill = new THREE.DirectionalLight(toColor(tv.accent), light ? 0.22 : 0.85);
    fill.position.set(-7, 5, -5);
    scene.add(fill);
    const centerGlow = new THREE.PointLight(accentColor.clone(), light ? 4 : 26, 26, 2);
    centerGlow.position.set(0, 2.5, 2.5);
    scene.add(centerGlow);

    // ---- floor: glossy slab with soft radial fade + neon grid -----------
    const floorAlphaCanvas = document.createElement('canvas');
    floorAlphaCanvas.width = 256;
    floorAlphaCanvas.height = 256;
    const faCtx = floorAlphaCanvas.getContext('2d');
    if (faCtx) {
      const g = faCtx.createRadialGradient(128, 128, 8, 128, 128, 128);
      g.addColorStop(0, light ? 'rgba(255,255,255,0.8)' : 'rgba(255,255,255,0.95)');
      g.addColorStop(light ? 0.34 : 0.42, light ? 'rgba(255,255,255,0.4)' : 'rgba(255,255,255,0.62)');
      g.addColorStop(light ? 0.62 : 0.72, light ? 'rgba(255,255,255,0.1)' : 'rgba(255,255,255,0.2)');
      g.addColorStop(1, 'rgba(255,255,255,0)');
      faCtx.fillStyle = g;
      faCtx.fillRect(0, 0, 256, 256);
    }
    const floorAlpha = new THREE.CanvasTexture(floorAlphaCanvas);
    floorAlpha.flipY = false;
    floorAlpha.needsUpdate = true;
    const floorMat = new THREE.MeshPhysicalMaterial({
      // Dark: smoked glass slab. Light: a whisper of cool slate on the page.
      color: light
        ? toColor(tv.border).clone().lerp(toColor(tv.accent), 0.18)
        : bgColor.clone().lerp(toColor(tv.border), 0.26),
      metalness: light ? 0.25 : 0.86,
      roughness: light ? 0.62 : 0.26,
      clearcoat: light ? 0.35 : 0.85,
      clearcoatRoughness: 0.22,
      envMapIntensity: light ? 0.28 : 0.95,
      transparent: true,
      opacity: light ? 0.22 : 0.68,
      alphaMap: floorAlpha,
      depthWrite: false,
    });
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(31, 17), floorMat);
    floor.rotation.x = -Math.PI / 2;
    floor.position.set(0, FLOOR_Y - 0.025, -1.2);
    world.add(floor);

    const grid = new THREE.GridHelper(28, 28, accentColor.clone(), toColor(tv.border));
    const gridMat = grid.material as THREE.LineBasicMaterial;
    gridMat.transparent = true;
    gridMat.opacity = light ? 0.38 : 0.42;
    gridMat.depthWrite = false;
    grid.position.set(0, FLOOR_Y, -1.2);
    world.add(grid);

    // ---- dynamic bar groups ---------------------------------------------
    const unitBox = new THREE.BoxGeometry(1, 1, 1);
    const barsGroup = new THREE.Group();
    const priceGridGroup = new THREE.Group();
    world.add(barsGroup);
    world.add(priceGridGroup);

    const hoverPlane = new THREE.Mesh(
      unitBox,
      new THREE.MeshBasicMaterial({
        color: accentColor.clone(),
        transparent: true,
        opacity: light ? 0.12 : 0.14,
        depthWrite: false,
        blending: light ? THREE.NormalBlending : THREE.AdditiveBlending,
      })
    );
    hoverPlane.visible = false;
    world.add(hoverPlane);

    let meta: BarMeta | null = null;
    let hoverIdx = -1;
    let priceMin = 0;
    let priceMax = 1;

    const clearGroup = (group: THREE.Group, sharedGeometry?: THREE.BufferGeometry) => {
      while (group.children.length > 0) {
        const child = group.children.pop() as THREE.Mesh;
        if (child.geometry && child.geometry !== sharedGeometry) child.geometry.dispose();
        const mat = child.material as THREE.Material | THREE.Material[] | undefined;
        if (Array.isArray(mat)) mat.forEach((m) => m.dispose());
        else if (mat) mat.dispose();
      }
    };

    const rebuildBars = (nextPayload: ChartOhlcv) => {
      clearGroup(barsGroup, unitBox);
      clearGroup(priceGridGroup);
      const valid = (nextPayload.bars || []).filter(
        (b) =>
          b &&
          Number.isFinite(Number(b.open)) &&
          Number.isFinite(Number(b.high)) &&
          Number.isFinite(Number(b.low)) &&
          Number.isFinite(Number(b.close))
      );
      const bars = valid.slice(-MAX_BARS);
      if (bars.length < 2) {
        meta = null;
        hoverIdx = -1;
        hoverPlane.visible = false;
        onHoverBarRef.current?.(null);
        return;
      }

      let lo = Infinity;
      let hi = -Infinity;
      let maxVol = 0;
      for (const b of bars) {
        lo = Math.min(lo, b.low);
        hi = Math.max(hi, b.high);
        maxVol = Math.max(maxVol, Number.isFinite(b.volume) ? b.volume : 0);
      }
      const span = hi - lo || Math.max(Math.abs(hi) * 0.01, 1);
      priceMin = lo - span * 0.07;
      priceMax = hi + span * 0.07;
      const priceY = (p: number) => ((p - priceMin) / (priceMax - priceMin) - 0.5) * PRICE_HEIGHT;

      const n = bars.length;
      const dx = WORLD_WIDTH / n;
      const bodyW = Math.max(0.018, dx * 0.6);
      const wickW = Math.max(0.018, dx * 0.13);
      const xs: number[] = [];
      const upIdx: number[] = [];
      const downIdx: number[] = [];
      bars.forEach((b, i) => {
        xs.push(-WORLD_WIDTH / 2 + (i + 0.5) * dx);
        if (b.close >= b.open) upIdx.push(i);
        else downIdx.push(i);
      });

      const dummy = new THREE.Object3D();
      const makeInstanced = (
        indices: number[],
        material: THREE.Material,
        kind: 'body' | 'wick'
      ): THREE.InstancedMesh | null => {
        if (indices.length === 0) return null;
        const mesh = new THREE.InstancedMesh(unitBox, material, indices.length);
        mesh.frustumCulled = false;
        indices.forEach((barIdx, k) => {
          const b = bars[barIdx];
          const yOpen = priceY(b.open);
          const yClose = priceY(b.close);
          const yHigh = priceY(b.high);
          const yLow = priceY(b.low);
          if (kind === 'body') {
            const h = Math.max(Math.abs(yClose - yOpen), 0.028);
            dummy.position.set(xs[barIdx], (yOpen + yClose) / 2, 0);
            dummy.scale.set(bodyW, h, 0.46);
          } else {
            const h = Math.max(yHigh - yLow, 0.028);
            dummy.position.set(xs[barIdx], (yHigh + yLow) / 2, 0);
            dummy.scale.set(wickW, h, 0.1);
          }
          dummy.quaternion.identity();
          dummy.updateMatrix();
          mesh.setMatrixAt(k, dummy.matrix);
        });
        mesh.instanceMatrix.needsUpdate = true;
        return mesh;
      };

      const bodyMatUp = new THREE.MeshStandardMaterial({
        color: upColor.clone(),
        emissive: upColor.clone(),
        emissiveIntensity: light ? 0.05 : 0.42,
        metalness: light ? 0.18 : 0.5,
        roughness: light ? 0.46 : 0.22,
        envMapIntensity: light ? 0.55 : 1.35,
      });
      const bodyMatDown = new THREE.MeshStandardMaterial({
        color: downColor.clone(),
        emissive: downColor.clone(),
        emissiveIntensity: light ? 0.05 : 0.42,
        metalness: light ? 0.18 : 0.5,
        roughness: light ? 0.46 : 0.22,
        envMapIntensity: light ? 0.55 : 1.35,
      });
      const wickMatUp = new THREE.MeshStandardMaterial({
        color: upColor.clone(),
        emissive: upColor.clone(),
        emissiveIntensity: light ? 0.1 : 0.8,
        metalness: light ? 0.18 : 0.4,
        roughness: light ? 0.44 : 0.25,
      });
      const wickMatDown = new THREE.MeshStandardMaterial({
        color: downColor.clone(),
        emissive: downColor.clone(),
        emissiveIntensity: light ? 0.1 : 0.8,
        metalness: light ? 0.18 : 0.4,
        roughness: light ? 0.44 : 0.25,
      });

      for (const mesh of [
        makeInstanced(upIdx, bodyMatUp, 'body'),
        makeInstanced(downIdx, bodyMatDown, 'body'),
        makeInstanced(upIdx, wickMatUp, 'wick'),
        makeInstanced(downIdx, wickMatDown, 'wick'),
      ]) {
        if (mesh) barsGroup.add(mesh);
      }
      // Dispose materials that ended up unused (empty side).
      if (upIdx.length === 0) {
        bodyMatUp.dispose();
        wickMatUp.dispose();
      }
      if (downIdx.length === 0) {
        bodyMatDown.dispose();
        wickMatDown.dispose();
      }

      // Volume columns on the floor behind the price bars.
      const volMesh = new THREE.InstancedMesh(
        unitBox,
        new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: light ? 0.34 : 0.44, depthWrite: false }),
        n
      );
      volMesh.frustumCulled = false;
      bars.forEach((b, i) => {
        const vol = Number.isFinite(b.volume) ? Math.max(0, b.volume) : 0;
        const h = 0.1 + (maxVol > 0 ? vol / maxVol : 0) * 1.35;
        dummy.position.set(xs[i], FLOOR_Y + 0.03 + h / 2, -1.65);
        dummy.scale.set(Math.max(bodyW * 0.92, 0.02), h, 0.26);
        dummy.quaternion.identity();
        dummy.updateMatrix();
        volMesh.setMatrixAt(i, dummy.matrix);
        volMesh.setColorAt(i, b.close >= b.open ? upColor : downColor);
      });
      volMesh.instanceMatrix.needsUpdate = true;
      if (volMesh.instanceColor) volMesh.instanceColor.needsUpdate = true;
      barsGroup.add(volMesh);

      // Glowing close-price neon ribbon + nodes.
      const closes = new Float32Array(n * 3);
      const closeVecs: THREE.Vector3[] = [];
      bars.forEach((b, i) => {
        const p = new THREE.Vector3(xs[i], priceY(b.close), 0.46);
        closeVecs.push(p);
        closes[i * 3] = p.x;
        closes[i * 3 + 1] = p.y;
        closes[i * 3 + 2] = p.z;
      });
      const closeGeo = new THREE.BufferGeometry();
      closeGeo.setAttribute('position', new THREE.BufferAttribute(closes, 3));
      const ribbonColor = accentColor.clone().lerp(new THREE.Color(0xffffff), 0.25);
      if (closeVecs.length >= 2) {
        const curve = new THREE.CatmullRomCurve3(closeVecs, false, 'centripetal', 0.5);
        const tube = new THREE.Mesh(
          new THREE.TubeGeometry(curve, Math.min(240, n * 2), 0.034, 5, false),
          new THREE.MeshBasicMaterial({
            color: ribbonColor,
            transparent: true,
            opacity: light ? 0.85 : 0.92,
            blending: light ? THREE.NormalBlending : THREE.AdditiveBlending,
            depthWrite: false,
          })
        );
        barsGroup.add(tube);
      }
      const closePoints = new THREE.Points(
        closeGeo,
        new THREE.PointsMaterial({
          map: glowTexture(),
          color: ribbonColor,
          size: 0.26,
          sizeAttenuation: true,
          transparent: true,
          opacity: light ? 0.85 : 0.95,
          depthWrite: false,
          blending: light ? THREE.NormalBlending : THREE.AdditiveBlending,
        })
      );
      barsGroup.add(closePoints);

      // Price grid lines + label metadata.
      const priceLevels: { y: number; price: number }[] = [];
      const levelCount = 5;
      for (let k = 0; k < levelCount; k += 1) {
        const frac = k / (levelCount - 1);
        const price = priceMin + frac * (priceMax - priceMin);
        const y = priceY(price);
        priceLevels.push({ y, price });
        const lineGeo = new THREE.BufferGeometry();
        lineGeo.setAttribute('position', new THREE.BufferAttribute(new Float32Array([-9.3, y, -0.7, 9.3, y, -0.7]), 3));
        const line = new THREE.LineSegments(
          lineGeo,
          new THREE.LineBasicMaterial({
            color: k === 0 ? accentColor : toColor(tv.border),
            transparent: true,
            opacity: light ? (k === 0 ? 0.5 : 0.55) : 0.34,
            depthWrite: false,
          })
        );
        priceGridGroup.add(line);
      }

      // Time ticks.
      const tickCount = 6;
      const timeTicks: { x: number; label: string }[] = [];
      for (let k = 0; k < tickCount; k += 1) {
        const idx = Math.round((k / (tickCount - 1)) * (n - 1));
        timeTicks.push({ x: xs[idx], label: tickLabel(bars[idx].time, nextPayload.interval) });
      }

      meta = { bars, xs, dx, priceLevels, timeTicks };
      hoverIdx = -1;
      hoverPlane.visible = false;
      onHoverBarRef.current?.(null);
      dirtyRef.current = true;
    };

    rebuildRef.current = rebuildBars;
    rebuildBars(dataRef.current.payload);

    // ---- camera state ----------------------------------------------------
    const size = { w: 1, h: 1 };
    let fit = 18;
    const bounds = { min: 8, max: 50 };
    const cam = { az: 0, pol: 1.24, dist: 17, look: new THREE.Vector3() };
    const goal = { az: 0, pol: 1.24, dist: 17, look: new THREE.Vector3() };
    let viewCursor = 0;

    const computeFit = (aspect: number): number =>
      clamp(9.9 / (Math.tan((FOV * Math.PI) / 360) * Math.max(0.5, aspect)), 13.5, 34);

    const applyPreset = (index: number) => {
      const preset = VIEW_PRESETS[((index % VIEW_PRESETS.length) + VIEW_PRESETS.length) % VIEW_PRESETS.length];
      goal.az = preset.az;
      goal.pol = preset.pol;
      goal.dist = clamp(fit * preset.distK, bounds.min, bounds.max);
      goal.look.set(0, 0, 0);
    };

    const layout = () => {
      const rect = wrap.getBoundingClientRect();
      const w = Math.max(240, Math.round(rect.width));
      const h = Math.max(200, Math.round(rect.height));
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      renderer.setPixelRatio(dpr);
      renderer.setSize(w, h, false);
      overlay.width = Math.round(w * dpr);
      overlay.height = Math.round(h * dpr);
      overlay.style.width = `${w}px`;
      overlay.style.height = `${h}px`;
      size.w = w;
      size.h = h;
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      const oldFit = fit;
      fit = computeFit(w / h);
      bounds.min = fit * 0.45;
      bounds.max = fit * 1.75;
      if (oldFit > 0) {
        const k = fit / oldFit;
        goal.dist = clamp(goal.dist * k, bounds.min, bounds.max);
        cam.dist = clamp(cam.dist * k, bounds.min, bounds.max);
      }
      // Resizing clears the axis overlay; force a repaint even when static.
      dirtyRef.current = true;
    };

    fit = computeFit(wrap.clientWidth / Math.max(1, wrap.clientHeight));
    goal.dist = clamp(fit * 0.98, 8, 50);
    cam.dist = goal.dist;
    layout();
    applyPreset(0);
    cam.az = goal.az;
    cam.pol = goal.pol;
    cam.dist = goal.dist;
    cam.look.copy(goal.look);

    const ro = new ResizeObserver(() => layout());
    ro.observe(wrap);

    // ---- overlay (price/time axis labels) --------------------------------
    const octx = overlay.getContext('2d');
    const proj = new THREE.Vector3();
    const project = (x: number, y: number, z: number) => {
      proj.set(x, y, z).project(camera);
      return { x: (proj.x * 0.5 + 0.5) * size.w, y: (-proj.y * 0.5 + 0.5) * size.h, vis: proj.z > -1 && proj.z < 1 };
    };

    const drawOverlay = () => {
      if (!octx) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      octx.setTransform(dpr, 0, 0, dpr, 0, 0);
      octx.clearRect(0, 0, size.w, size.h);
      if (!meta) return;
      const W = size.w;
      const H = size.h;
      const p = dataRef.current.precision;

      octx.font = '500 9.5px "JetBrains Mono", monospace';
      octx.textBaseline = 'middle';
      // Label pills sit on top of the glossy floor; in light mode tint them
      // slightly cool so they read as chips rather than vanish on white.
      const pillBg: RGB = light
        ? [tv.border[0] * 0.5 + tv.bg[0] * 0.5, tv.border[1] * 0.5 + tv.bg[1] * 0.5, tv.border[2] * 0.5 + tv.bg[2] * 0.5]
        : tv.bg;
      const pillAlpha = light ? 0.84 : 0.55;

      // price labels along the left edge
      octx.textAlign = 'right';
      for (const level of meta.priceLevels) {
        const sp = project(-WORLD_WIDTH / 2 - 0.25, level.y, 0.6);
        if (!sp.vis) continue;
        const label = formatPrice(level.price, p);
        const tw = octx.measureText(label).width;
        const px = clamp(sp.x - 8, tw + 8, W * 0.3);
        const py = clamp(sp.y, 12, H - 12);
        octx.fillStyle = rgbaStr(pillBg, pillAlpha);
        roundRectPath(octx, px - tw - 4, py - 7.5, tw + 8, 15, 4);
        octx.fill();
        octx.fillStyle = rgbaStr(tv.textDim, 0.9);
        octx.fillText(label, px, py + 0.5);
      }

      // time labels under the floor
      if (W >= 420 && meta.timeTicks.length > 0) {
        octx.textAlign = 'center';
        octx.font = '500 9px "JetBrains Mono", monospace';
        let lastRight = -999;
        for (const tick of meta.timeTicks) {
          const sp = project(tick.x, FLOOR_Y, 1.4);
          if (!sp.vis) continue;
          const tw = octx.measureText(tick.label).width;
          const tx = clamp(sp.x, tw / 2 + 6, W - tw / 2 - 6);
          if (tx - tw / 2 < lastRight + 8) continue;
          lastRight = tx + tw / 2;
          const ty = clamp(sp.y + 16, 12, H - 8);
          octx.fillStyle = rgbaStr(pillBg, light ? 0.84 : 0.5);
          roundRectPath(octx, tx - tw / 2 - 4, ty - 7, tw + 8, 14, 4);
          octx.fill();
          octx.fillStyle = rgbaStr(tv.textDim, 0.82);
          octx.fillText(tick.label, tx, ty + 0.5);
        }
      }
    };

    // ---- hover pick + pointer interaction --------------------------------
    const pickBar = (mx: number, my: number): number => {
      if (!meta) return -1;
      const W = size.w;
      if (mx < 0 || my < 0 || mx > W || my > size.h) return -1;
      let best = -1;
      let bestDist = Infinity;
      for (let i = 0; i < meta.xs.length; i += 1) {
        const sp = project(meta.xs[i], 0, 0.35);
        const d = Math.abs(sp.x - mx);
        if (d < bestDist) {
          bestDist = d;
          best = i;
        }
      }
      const a = project(meta.xs[0], 0, 0.35);
      const b = project(meta.xs[1], 0, 0.35);
      const spacing = Math.abs(b.x - a.x);
      const threshold = Math.max(10, spacing * 0.68);
      return bestDist <= threshold ? best : -1;
    };

    const setHover = (idx: number, mx: number, my: number) => {
      if (idx < 0 || !meta) {
        if (hoverIdx !== -1) {
          hoverIdx = -1;
          hoverPlane.visible = false;
          onHoverBarRef.current?.(null);
          dirtyRef.current = true;
        }
        return;
      }
      if (idx !== hoverIdx) {
        hoverIdx = idx;
        hoverPlane.visible = true;
        const cols = Math.max(meta.dx * 0.86, 0.06);
        hoverPlane.scale.set(cols, PRICE_HEIGHT + 0.9, 1.5);
        hoverPlane.position.set(meta.xs[idx], 0.05, 0);
        const offset = Math.max(0, dataRef.current.payload.bars.length - MAX_BARS);
        onHoverBarRef.current?.(idx + offset);
        dirtyRef.current = true;
      }
      setTooltip((prev) => {
        const tipW = 216;
        const tipH = 126;
        const x = clamp(mx + 16, 8, Math.max(8, size.w - tipW - 8));
        const y = clamp(my + 16, 8, Math.max(8, size.h - tipH - 8));
        return prev && prev.idx === idx && Math.abs(prev.x - x) < 4 && Math.abs(prev.y - y) < 4 ? prev : { idx, x, y };
      });
    };

    const drag = { active: false, pointerId: -1, lastX: 0, lastY: 0, moved: false, startX: 0, startY: 0 };

    const onPointerDown = (e: PointerEvent) => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      drag.active = true;
      drag.pointerId = e.pointerId;
      drag.lastX = e.clientX;
      drag.lastY = e.clientY;
      drag.startX = e.clientX;
      drag.startY = e.clientY;
      drag.moved = false;
      try {
        canvas.setPointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      const rect = wrap.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      if (drag.active && drag.pointerId === e.pointerId) {
        const dx = e.clientX - drag.lastX;
        const dy = e.clientY - drag.lastY;
        if (!drag.moved && Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY) > 4) {
          drag.moved = true;
          canvas.style.cursor = 'grabbing';
          setTooltip(null);
          setHover(-1, mx, my);
        }
        if (drag.moved) {
          drag.lastX = e.clientX;
          drag.lastY = e.clientY;
          goal.az -= dx * 0.006;
          goal.pol = clamp(goal.pol - dy * 0.004, 0.5, 1.47);
          dirtyRef.current = true;
        }
        return;
      }
      if (e.pointerType && e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
      const idx = pickBar(mx, my);
      setHover(idx, mx, my);
      if (idx >= 0) {
        canvas.style.cursor = 'pointer';
      } else {
        setTooltip((prev) => (prev ? null : prev));
        canvas.style.cursor = 'grab';
      }
    };

    const onPointerUp = (e: PointerEvent) => {
      if (!drag.active || drag.pointerId !== e.pointerId) return;
      drag.active = false;
      try {
        canvas.releasePointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
      canvas.style.cursor = drag.moved ? 'grab' : canvas.style.cursor;
      dirtyRef.current = true;
    };

    const onPointerLeave = () => {
      if (drag.active) return;
      setHover(-1, 0, 0);
      setTooltip((prev) => (prev ? null : prev));
      canvas.style.cursor = 'grab';
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY > 0 ? 1.09 : 0.92;
      goal.dist = clamp(goal.dist * factor, bounds.min, bounds.max);
      dirtyRef.current = true;
    };

    const onDblClick = () => {
      viewCursor = 0;
      applyPreset(0);
      dirtyRef.current = true;
    };

    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerup', onPointerUp);
    canvas.addEventListener('pointercancel', onPointerUp);
    canvas.addEventListener('pointerleave', onPointerLeave);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    canvas.addEventListener('dblclick', onDblClick);

    const onLost = (event: Event) => {
      event.preventDefault();
      errorRef.current?.();
    };
    canvas.addEventListener('webglcontextlost', onLost);

    let visible = true;
    const io = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry) visible = entry.isIntersecting;
      },
      { threshold: 0.01 }
    );
    io.observe(wrap);

    // ---- expose handle + toolbar API -------------------------------------
    apiRef.current = {
      setView: (index: number) => {
        viewCursor = ((index % VIEW_PRESETS.length) + VIEW_PRESETS.length) % VIEW_PRESETS.length;
        applyPreset(viewCursor);
        dirtyRef.current = true;
      },
      reset: () => {
        viewCursor = 0;
        applyPreset(0);
        dirtyRef.current = true;
      },
      zoomBy: (factor: number) => {
        goal.dist = clamp(goal.dist * factor, bounds.min, bounds.max);
        dirtyRef.current = true;
      },
    };

    const screenshot = () => {
      try {
        renderer.render(scene, camera);
        drawOverlay();
        const out = document.createElement('canvas');
        out.width = renderer.domElement.width;
        out.height = renderer.domElement.height;
        const ctx = out.getContext('2d');
        if (!ctx) return;
        ctx.drawImage(renderer.domElement, 0, 0);
        ctx.drawImage(overlay, 0, 0, out.width, out.height);
        out.toBlob((blob) => {
          if (!blob) return;
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          const p = dataRef.current.payload;
          a.href = url;
          a.download = `${(p.symbol || 'chart').replace(/[^A-Za-z0-9_-]+/g, '_')}_${p.interval}_3d.png`;
          document.body.appendChild(a);
          a.click();
          a.remove();
          setTimeout(() => URL.revokeObjectURL(url), 1500);
        }, 'image/png');
      } catch {
        /* capture failure is non-fatal */
      }
    };

    const fitContent = () => {
      viewCursor = 0;
      applyPreset(0);
      dirtyRef.current = true;
    };

    registerHandleRef.current?.({ screenshot, fitContent });

    // ---- render loop -----------------------------------------------------
    const clock = new THREE.Clock();
    let raf = 0;
    let first = true;
    const camOffset = new THREE.Vector3();

    const paint = (animate: boolean, dt: number) => {
      const t = animate ? clock.elapsedTime : 0;
      if (animate) {
        if (autoRotateRef.current && !(drag.active && drag.moved)) goal.az += dt * 0.13;
        cam.az = damp(cam.az, goal.az, 7, dt);
        cam.pol = damp(cam.pol, goal.pol, 7, dt);
        cam.dist = damp(cam.dist, goal.dist, 6, dt);
        dampVec(cam.look, goal.look, 6, dt);
      } else {
        cam.az = goal.az;
        cam.pol = goal.pol;
        cam.dist = goal.dist;
        cam.look.copy(goal.look);
      }
      const sinPol = Math.sin(cam.pol);
      camOffset.set(cam.dist * sinPol * Math.sin(cam.az), cam.dist * Math.cos(cam.pol), cam.dist * sinPol * Math.cos(cam.az));
      camera.position.copy(cam.look).add(camOffset);
      camera.lookAt(cam.look);

      if (animate) {
        (hoverPlane.material as THREE.MeshBasicMaterial).opacity = (light ? 0.08 : 0.11) + (light ? 0.04 : 0.05) * Math.sin(t * 3.2);
        const pointLightPulse = 1 + 0.08 * Math.sin(t * 1.8);
        centerGlow.intensity = (light ? 4 : 26) * pointLightPulse;
        floor.rotation.z = 0;
      }

      drawOverlay();
      renderer.render(scene, camera);
      if (first) {
        first = false;
        setReady(true);
      }
    };

    const frame = () => {
      raf = requestAnimationFrame(frame);
      const animate = !reducedRef.current;
      if (!animate && !dirtyRef.current) {
        clock.getDelta();
        return;
      }
      if (!visible || document.hidden) {
        clock.getDelta();
        return;
      }
      const dt = Math.min(0.05, clock.getDelta());
      if (!animate) dirtyRef.current = false;
      paint(animate, dt);
    };
    raf = requestAnimationFrame(frame);

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
      canvas.removeEventListener('pointerdown', onPointerDown);
      canvas.removeEventListener('pointermove', onPointerMove);
      canvas.removeEventListener('pointerup', onPointerUp);
      canvas.removeEventListener('pointercancel', onPointerUp);
      canvas.removeEventListener('pointerleave', onPointerLeave);
      canvas.removeEventListener('wheel', onWheel);
      canvas.removeEventListener('dblclick', onDblClick);
      canvas.removeEventListener('webglcontextlost', onLost);
      registerHandleRef.current?.(null);
      rebuildRef.current = null;
      apiRef.current = null;
      clearGroup(barsGroup, unitBox);
      clearGroup(priceGridGroup);
      disposeTree(world);
      unitBox.dispose();
      floorAlpha.dispose();
      renderer.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [themeVersion]);

  // ---- rebuild bars when the underlying data changes ---------------------
  useEffect(() => {
    rebuildRef.current?.(dataRef.current.payload);
    dirtyRef.current = true;
  }, [barsKey, themeVersion]);

  useEffect(() => {
    dirtyRef.current = true;
  }, [autoRotate, reducedMotion]);

  // Map the hovered (windowed) bar index back into the full payload series.
  const hoveredOffset = tooltip ? Math.max(0, payload.bars.length - MAX_BARS) + tooltip.idx : 0;
  const bar = tooltip ? payload.bars[hoveredOffset] : null;

  const cycleView = () => {
    const next = (viewIndex + 1) % VIEW_PRESETS.length;
    setViewIndex(next);
    apiRef.current?.setView(next);
    dirtyRef.current = true;
  };
  const resetView = () => {
    setViewIndex(0);
    setAutoRotate(false);
    apiRef.current?.reset();
    dirtyRef.current = true;
  };
  const viewName = VIEW_PRESETS[viewIndex % VIEW_PRESETS.length].name;

  // Theme-aware chrome styling (CSS vars; no extra state needed).
  const tvChromeBg = 'color-mix(in srgb, var(--tv-bg) 78%, transparent)';
  const tvLight = document.documentElement.getAttribute('data-theme') === 'light';

  return (
    <div
      ref={wrapRef}
      className="absolute inset-0 overflow-hidden"
      style={{ background: TV.bg, color: TV.text }}
      data-testid="chart-3d-view"
    >
      <canvas
        ref={canvasRef}
        aria-label={`3D candlestick chart for ${payload.symbol} ${payload.interval} — ${payload.bars.length} bars`}
        role="img"
        className={`absolute inset-0 block h-full w-full${ready ? ' opacity-100' : ' opacity-0'}`}
        style={{ touchAction: 'pan-y', cursor: 'grab', transition: 'opacity 0.4s ease' }}
      />
      <canvas ref={overlayRef} aria-hidden="true" className="pointer-events-none absolute inset-0 z-10 block h-full w-full" />

      {/* 3D controls */}
      <div
        className="absolute bottom-2.5 right-2.5 z-20 flex items-center gap-0.5 rounded-lg border p-1 shadow-lg backdrop-blur-md"
        style={{ borderColor: TV.border, background: tvChromeBg }}
        role="toolbar"
        aria-label="3D chart view controls"
      >
        <button type="button" title="Zoom in" aria-label="Zoom in 3D chart" style={chromeButton(false, tvLight)} onClick={() => apiRef.current?.zoomBy(0.86)}>
          <ZoomIn size={13} aria-hidden="true" />
        </button>
        <button type="button" title="Zoom out" aria-label="Zoom out 3D chart" style={chromeButton(false, tvLight)} onClick={() => apiRef.current?.zoomBy(1.16)}>
          <ZoomOut size={13} aria-hidden="true" />
        </button>
        <button
          type="button"
          title={reducedMotion ? 'Auto-rotate disabled (reduced motion)' : autoRotate ? 'Pause auto-rotate' : 'Resume auto-rotate'}
          aria-label={autoRotate ? 'Pause 3D auto-rotate' : 'Resume 3D auto-rotate'}
          aria-pressed={autoRotate && !reducedMotion}
          disabled={reducedMotion}
          style={{ ...chromeButton(autoRotate && !reducedMotion, tvLight), opacity: reducedMotion ? 0.4 : 1 }}
          onClick={() => setAutoRotate((v) => !v)}
        >
          {autoRotate && !reducedMotion ? <Pause size={13} aria-hidden="true" /> : <Play size={13} aria-hidden="true" />}
        </button>
        <button
          type="button"
          title={`Camera view: ${viewName} — click to cycle`}
          aria-label={`Camera view: ${viewName}. Click to cycle view.`}
          style={chromeButton(false, tvLight)}
          onClick={cycleView}
        >
          {VIEW_PRESETS[viewIndex % VIEW_PRESETS.length].short}
        </button>
        <button type="button" title="Reset 3D view" aria-label="Reset 3D chart view" style={chromeButton(false, tvLight)} onClick={resetView}>
          <RotateCcw size={13} aria-hidden="true" />
        </button>
      </div>

      {/* interaction hint */}
      <div
        className="pointer-events-none absolute bottom-2.5 left-2.5 z-20 hidden items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[9px] uppercase tracking-wider sm:flex"
        style={{ borderColor: TV.border, background: tvChromeBg, color: TV.textDim }}
      >
        <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: TV.accent }} aria-hidden="true" />
        {reducedMotion
          ? 'Static reduced-motion 3D view · drag to orbit'
          : `3D ${viewName} view · drag to orbit · scroll to zoom · double-click reset`}
      </div>

      {/* hover tooltip */}
      {tooltip && bar && (
        <div
          className="pointer-events-none absolute z-30 w-[216px] rounded-lg border p-2 text-left shadow-2xl backdrop-blur-xl"
          style={{ left: tooltip.x, top: tooltip.y, borderColor: TV.borderLight, background: TV.glassStrong, color: TV.text }}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="truncate font-mono text-[10px] font-bold" style={{ color: TV.textStrong }}>
              {payload.symbol} · {interval}
            </span>
            <span
              className="rounded px-1 py-px font-mono text-[9px] font-bold"
              style={{
                background: bar.close >= bar.open ? 'rgba(0,229,170,0.14)' : 'rgba(255,77,109,0.14)',
                color: bar.close >= bar.open ? TV.up : TV.down,
              }}
            >
              {bar.close >= bar.open ? '+' : ''}
              {(((bar.close - bar.open) / (bar.open || 1)) * 100).toFixed(2)}%
            </span>
          </div>
          <div className="mt-1 font-mono text-[9px]" style={{ color: TV.textDim }}>
            {fullTimeLabel(bar.time, interval)} · bar {hoveredOffset + 1}/{payload.bars.length}
          </div>
          <div className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[10px] tabular-nums">
            <span style={{ color: TV.textDim }}>O <span style={{ color: TV.text }}>{formatPrice(bar.open, precision)}</span></span>
            <span style={{ color: TV.textDim }}>H <span style={{ color: TV.text }}>{formatPrice(bar.high, precision)}</span></span>
            <span style={{ color: TV.textDim }}>L <span style={{ color: TV.text }}>{formatPrice(bar.low, precision)}</span></span>
            <span style={{ color: TV.textDim }}>C <span style={{ color: TV.text }}>{formatPrice(bar.close, precision)}</span></span>
          </div>
          <div className="mt-1 font-mono text-[9px]" style={{ color: TV.textMuted }}>
            Vol {formatCompact(bar.volume)} · real bars · {payload.source}
          </div>
        </div>
      )}

      {/* visually hidden full time description for screen readers on hover */}
      {bar && (
        <span className="sr-only" aria-live="polite">
          {formatBarTime(bar.time, interval)} open {formatPrice(bar.open, precision)} high{' '}
          {formatPrice(bar.high, precision)} low {formatPrice(bar.low, precision)} close{' '}
          {formatPrice(bar.close, precision)} volume {formatCompact(bar.volume)}
        </span>
      )}
    </div>
  );
}

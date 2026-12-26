import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import {
  clamp,
  parseCssColor,
  readThemePalette,
  supportsWebGL,
  useReducedMotion,
  useThemeVersion,
  type RGB,
} from './three/env';
import {
  createRenderer,
  damp,
  dampVec,
  roundRectPath,
  studioEnvTexture,
  toColor,
} from './three/core';

export interface SeriesSceneSeries {
  key: string;
  name: string;
  /** CSS hex / rgb colour for the series. */
  color: string;
  values: Array<number | null>;
  kind?: 'area' | 'line' | 'bar';
}

export interface SeriesScene3DProps {
  labels: string[];
  series: SeriesSceneSeries[];
  /** Stack bar series on top of each other (default true when bars are used). */
  stacked?: boolean;
  /** Full-precision value formatter for tooltips / screen readers. */
  valueFormat?: (value: number) => string;
  /** Compact formatter for the y-axis labels. */
  axisFormat?: (value: number) => string;
  ariaLabel: string;
  onError?: () => void;
}

interface TipState {
  idx: number;
  x: number;
  y: number;
}

interface SeriesMeta {
  mode: 'ribbon' | 'bars';
  xs: number[];
  lo: number;
  hi: number;
  axisTicks: { y: number; value: number }[];
  xTicks: { x: number; label: string }[];
}

const FOV = 36;
const WORLD_WIDTH = 17.4;
const HEIGHT = 6;
const BASE = -HEIGHT / 2;

function rgbaStr(c: RGB, a: number): string {
  return `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${a.toFixed(3)})`;
}

function compactNumber(v: number): string {
  const abs = Math.abs(v);
  if (abs >= 1e9) return `${(v / 1e9).toFixed(1)}B`;
  if (abs >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (abs >= 1e4) return `${(v / 1e3).toFixed(1)}K`;
  if (abs >= 100) return Math.round(v).toLocaleString();
  if (abs >= 10) return v.toFixed(1);
  return v.toFixed(2);
}

function useDataKey(labels: string[], series: SeriesSceneSeries[], stacked: boolean | undefined): string {
  return useMemo(
    () =>
      [
        labels.length,
        stacked ? 's' : 'n',
        // First/last labels + a stride through the whole series so re-ordered or
        // refreshed data rebuilds while identical polling payloads stay stable.
        labels[0] ?? '',
        labels[labels.length - 1] ?? '',
        labels[Math.floor(labels.length / 2)] ?? '',
        ...series.map((s) => {
          const last = s.values.length - 1;
          let sum = 0;
          for (let i = 0; i < s.values.length; i += 1) sum += Number(s.values[i] ?? 0);
          return `${s.key}:${s.kind ?? ''}:${s.values.length}:${s.values[0] ?? ''}:${s.values[last] ?? ''}:${sum.toFixed(3)}`;
        }),
      ].join('~'),
    [labels, series, stacked]
  );
}

/**
 * SeriesScene3D — a photorealistic, lazy-loaded three.js chart surface for real
 * numeric series. Renders either glossy stacked 3D bars (sentiment mix) or
 * extruded area/line ribbons over a glass floor (equity curves, benchmarks).
 * Supports drag-orbit, wheel zoom, hover inspection with a tooltip, theme-aware
 * palettes and reduced-motion static frames. Falls back to the caller's 2D
 * chart when WebGL is unavailable or the scene fails to initialise.
 */
export default function SeriesScene3D({
  labels,
  series,
  stacked,
  valueFormat,
  axisFormat,
  ariaLabel,
  onError,
}: SeriesScene3DProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const overlayRef = useRef<HTMLCanvasElement>(null);

  const [ready, setReady] = useState(false);
  const [tip, setTip] = useState<TipState | null>(null);

  const fmtRef = useRef({ valueFormat, axisFormat, labels, series, stacked });
  fmtRef.current = { valueFormat, axisFormat, labels, series, stacked };
  const errorRef = useRef(onError);
  errorRef.current = onError;
  const reducedMotion = useReducedMotion();
  const reducedRef = useRef(reducedMotion);
  reducedRef.current = reducedMotion;
  const themeVersion = useThemeVersion();
  const dirtyRef = useRef(true);
  const rebuildRef = useRef<(() => void) | null>(null);
  const dataKey = useDataKey(labels, series, stacked);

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
      renderer = createRenderer(canvas, { alpha: true, antialias: true });
    } catch {
      errorRef.current?.();
      return;
    }

    const base = readThemePalette();
    const styles = getComputedStyle(document.documentElement);
    const light = base.light;
    const read = (name: string, fallback: RGB) => parseCssColor(styles.getPropertyValue(name), fallback);
    const borderRgb = read('--color-border', base.border);
    const textDimRgb = read('--gray-400', base.gray400);
    const accentRgb = read('--color-accent', base.accent);
    const infoRgb = read('--color-info', base.info);
    const bgRgb = light ? read('--color-surface', [250, 252, 255]) : read('--color-base', base.base);
    const accentColor = toColor(accentRgb);
    const infoColor = toColor(infoRgb);
    // Series colours may be hex, rgb() or var(--token); resolve against the
    // current theme so the same series reads well in dark and light.
    const readColor = (raw: string, fallback: RGB): RGB => {
      const m = /^var\(\s*(--[\w-]+)\s*\)$/.exec((raw || '').trim());
      if (m) return parseCssColor(styles.getPropertyValue(m[1]), fallback);
      return parseCssColor(raw, fallback);
    };

    renderer.setClearColor(0x000000, 0);
    renderer.toneMappingExposure = light ? 0.95 : 1.12;

    const scene = new THREE.Scene();
    scene.environment = studioEnvTexture({
      accent: accentRgb,
      info: infoRgb,
      purple: base.purple,
      base: bgRgb,
      light,
    });
    scene.environmentIntensity = light ? 0.36 : 0.8;

    const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 200);
    const world = new THREE.Group();
    scene.add(world);

    // ---- lighting (matters for PBR bars; ribbons are unlit) --------------
    scene.add(new THREE.AmbientLight(0xffffff, light ? 0.5 : 0.42));
    const key = new THREE.DirectionalLight(0xffffff, light ? 1.3 : 2.5);
    key.position.set(5, 11, 8);
    scene.add(key);
    const fill = new THREE.DirectionalLight(infoColor.clone(), light ? 0.22 : 0.8);
    fill.position.set(-8, 4, -4);
    scene.add(fill);
    const rim = new THREE.PointLight(accentColor.clone(), light ? 3 : 16, 30, 2);
    rim.position.set(0, 2.5, 4);
    scene.add(rim);

    // ---- floor: glass slab with soft radial fade + faint grid ------------
    const floorY = BASE - 0.62;
    const alphaCanvas = document.createElement('canvas');
    alphaCanvas.width = 256;
    alphaCanvas.height = 256;
    const actx = alphaCanvas.getContext('2d');
    if (actx) {
      const g = actx.createRadialGradient(128, 128, 6, 128, 128, 128);
      g.addColorStop(0, light ? 'rgba(255,255,255,0.75)' : 'rgba(255,255,255,0.9)');
      g.addColorStop(light ? 0.36 : 0.45, light ? 'rgba(255,255,255,0.34)' : 'rgba(255,255,255,0.55)');
      g.addColorStop(light ? 0.66 : 0.75, light ? 'rgba(255,255,255,0.08)' : 'rgba(255,255,255,0.16)');
      g.addColorStop(1, 'rgba(255,255,255,0)');
      actx.fillStyle = g;
      actx.fillRect(0, 0, 256, 256);
    }
    const floorAlpha = new THREE.CanvasTexture(alphaCanvas);
    floorAlpha.flipY = false;
    floorAlpha.needsUpdate = true;
    const floorMat = new THREE.MeshPhysicalMaterial({
      color: light ? toColor(borderRgb).clone().lerp(infoColor, 0.2) : toColor(bgRgb).clone().lerp(toColor(borderRgb), 0.35),
      metalness: light ? 0.22 : 0.82,
      roughness: light ? 0.6 : 0.28,
      clearcoat: light ? 0.32 : 0.82,
      clearcoatRoughness: 0.24,
      envMapIntensity: light ? 0.25 : 0.9,
      transparent: true,
      opacity: light ? 0.2 : 0.6,
      alphaMap: floorAlpha,
      depthWrite: false,
    });
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(30, 13), floorMat);
    floor.rotation.x = -Math.PI / 2;
    floor.position.set(0, floorY, -0.6);
    world.add(floor);

    const grid = new THREE.GridHelper(28, 28, accentColor.clone(), toColor(borderRgb));
    const gridMat = grid.material as THREE.LineBasicMaterial;
    gridMat.transparent = true;
    gridMat.opacity = light ? 0.32 : 0.36;
    gridMat.depthWrite = false;
    grid.position.set(0, floorY + 0.01, -0.6);
    world.add(grid);

    // Shared geometries (never disposed by clearDynamic).
    const unitBox = new THREE.BoxGeometry(1, 1, 1);
    const pointGeo = new THREE.SphereGeometry(0.085, 10, 10);

    const dynamic = new THREE.Group();
    world.add(dynamic);

    const clearDynamic = () => {
      while (dynamic.children.length > 0) {
        const child = dynamic.children.pop() as THREE.Object3D;
        child.traverse((o) => {
          const m = o as THREE.Mesh;
          if (m.geometry && m.geometry !== unitBox && m.geometry !== pointGeo) m.geometry.dispose();
          const mat = (m as unknown as { material?: THREE.Material | THREE.Material[] }).material;
          if (Array.isArray(mat)) mat.forEach((x) => x.dispose());
          else if (mat) mat.dispose();
        });
      }
    };

    const hoverMat = new THREE.MeshBasicMaterial({
      color: accentColor.clone(),
      transparent: true,
      opacity: light ? 0.1 : 0.12,
      depthWrite: false,
      blending: light ? THREE.NormalBlending : THREE.AdditiveBlending,
      toneMapped: false,
    });
    const hoverPlane = new THREE.Mesh(unitBox, hoverMat);
    hoverPlane.visible = false;
    world.add(hoverPlane);

    let meta: SeriesMeta | null = null;
    let hoverIdx = -1;

    // ---- data -> geometry -------------------------------------------------
    const build = () => {
      clearDynamic();
      const data = fmtRef.current;
      const n = data.labels.length;
      const allBars = data.series.length > 0 && data.series.every((s) => (s.kind || 'line') === 'bar');
      const hasArea = data.series.some((s) => s.kind === 'area');
      const mode: SeriesMeta['mode'] = allBars && !hasArea ? 'bars' : 'ribbon';
      if (n < 2 || data.series.length === 0) {
        meta = null;
        hoverIdx = -1;
        hoverPlane.visible = false;
        return;
      }

      const xs: number[] = [];
      if (mode === 'bars') {
        const dx = WORLD_WIDTH / n;
        for (let i = 0; i < n; i += 1) xs.push(-WORLD_WIDTH / 2 + (i + 0.5) * dx);
      } else {
        for (let i = 0; i < n; i += 1) xs.push(-WORLD_WIDTH / 2 + (i / (n - 1)) * WORLD_WIDTH);
      }

      if (mode === 'bars') {
        // ---- glossy stacked 3D bars --------------------------------------
        const isStacked = data.stacked !== false;
        const totals = new Array<number>(n).fill(0);
        let maxTotal = 0;
        for (let i = 0; i < n; i += 1) {
          let t = 0;
          let m = 0;
          for (const s of data.series) {
            const v = Number(s.values[i] ?? 0);
            if (!Number.isFinite(v) || v <= 0) continue;
            t += v;
            m = Math.max(m, v);
          }
          totals[i] = isStacked ? t : m;
          maxTotal = Math.max(maxTotal, totals[i]);
        }
        if (maxTotal <= 0) {
          meta = null;
          return;
        }
        const dx = WORLD_WIDTH / n;
        const colW = dx * 0.62;
        const dummy = new THREE.Object3D();
        const accum = new Array<number>(n).fill(0);
        const yMax = maxTotal * 1.08;

        for (const s of data.series) {
          const col = toColor(readColor(s.color, accentRgb));
          const mat = new THREE.MeshPhysicalMaterial({
            color: col,
            roughness: light ? 0.42 : 0.26,
            metalness: light ? 0.08 : 0.32,
            clearcoat: light ? 0.35 : 0.7,
            clearcoatRoughness: 0.22,
            emissive: col,
            emissiveIntensity: light ? 0.03 : 0.22,
            envMapIntensity: light ? 0.4 : 1.05,
          });
          const count = s.values.reduce<number>((acc, v, i) => {
            const num = Number(v ?? 0);
            return acc + (i < n && Number.isFinite(num) && num > 0 ? 1 : 0);
          }, 0);
          if (count === 0) {
            mat.dispose();
            continue;
          }
          const mesh = new THREE.InstancedMesh(unitBox, mat, count);
          mesh.frustumCulled = false;
          let k = 0;
          for (let i = 0; i < n; i += 1) {
            const num = Number(s.values[i] ?? 0);
            if (!Number.isFinite(num) || num <= 0) continue;
            const baseVal = isStacked ? accum[i] : 0;
            const h = Math.max(0.02, (num / yMax) * HEIGHT);
            const y0 = BASE + (baseVal / yMax) * HEIGHT;
            dummy.position.set(xs[i], y0 + h / 2, 0);
            dummy.scale.set(colW, h, 1.25);
            dummy.quaternion.identity();
            dummy.updateMatrix();
            mesh.setMatrixAt(k, dummy.matrix);
            k += 1;
            if (isStacked) accum[i] += num;
          }
          mesh.instanceMatrix.needsUpdate = true;
          dynamic.add(mesh);
        }

        const axisTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => ({
          y: BASE + f * (HEIGHT * 0.96),
          value: f * yMax,
        }));
        const tickCount = Math.min(5, n);
        const xTicks: SeriesMeta['xTicks'] = [];
        for (let k = 0; k < tickCount; k += 1) {
          const idx = Math.round((k / Math.max(1, tickCount - 1)) * (n - 1));
          xTicks.push({ x: xs[idx], label: data.labels[idx] ?? '' });
        }
        hoverPlane.scale.set(Math.max(colW * 1.18, dx * 0.8), HEIGHT + 0.5, 1.65);
        hoverPlane.position.set(0, BASE + (HEIGHT + 0.5) / 2, -0.05);
        meta = { mode, xs, lo: 0, hi: yMax, axisTicks, xTicks };
      } else {
        // ---- ribbons: area surfaces + glowing line tubes ------------------
        const allVals: number[] = [];
        for (const s of data.series) {
          for (let i = 0; i < n; i += 1) {
            const v = Number(s.values[i]);
            if (s.values[i] !== null && s.values[i] !== undefined && Number.isFinite(v)) allVals.push(v);
          }
        }
        if (allVals.length === 0) {
          meta = null;
          return;
        }
        let lo = Math.min(...allVals);
        let hi = Math.max(...allVals);
        const span = hi - lo;
        const pad = span > 0 ? span * 0.12 : Math.max(Math.abs(hi) * 0.06, 1);
        lo -= pad;
        hi += pad;
        const yOf = (v: number) => ((v - lo) / (hi - lo) - 0.5) * HEIGHT;
        const areaFloor = BASE - 0.2;

        for (const s of data.series) {
          const kind = s.kind || 'line';
          const raw = readColor(s.color, accentRgb);
          const col = toColor(raw);
          const bright = col.clone().lerp(new THREE.Color(0xffffff), light ? 0 : 0.16);

          // contiguous finite runs so gaps are never bridged with fake data
          const runs: number[][] = [];
          let run: number[] = [];
          for (let i = 0; i < n; i += 1) {
            const v = Number(s.values[i]);
            if (s.values[i] !== null && s.values[i] !== undefined && Number.isFinite(v)) run.push(i);
            else if (run.length) {
              runs.push(run);
              run = [];
            }
          }
          if (run.length) runs.push(run);

          for (const r of runs) {
            if (kind === 'area' && r.length >= 2) {
              const positions: number[] = [];
              const colors: number[] = [];
              const indices: number[] = [];
              r.forEach((idx, k) => {
                const x = xs[idx];
                const y = yOf(Number(s.values[idx]));
                positions.push(x, y, 0, x, areaFloor, 0);
                if (light) {
                  // RGBA (4 components/vertex): soft wash at the line, almost
                  // clear at the floor.
                  colors.push(raw[0] / 255, raw[1] / 255, raw[2] / 255, 0.45, raw[0] / 255, raw[1] / 255, raw[2] / 255, 0.02);
                } else {
                  // Additive fade (3 components/vertex): lit at the line, black
                  // at the floor so the surface dissolves into the backdrop.
                  colors.push(col.r * 0.72, col.g * 0.72, col.b * 0.72, 0, 0, 0);
                }
                if (k > 0) {
                  const a = (k - 1) * 2;
                  indices.push(a, a + 2, a + 1, a + 1, a + 2, a + 3);
                }
              });
              const geo = new THREE.BufferGeometry();
              geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
              geo.setAttribute('color', new THREE.Float32BufferAttribute(colors, light ? 4 : 3));
              geo.setIndex(indices);
              const mat = new THREE.MeshBasicMaterial({
                vertexColors: true,
                transparent: true,
                depthWrite: false,
                side: THREE.DoubleSide,
                blending: light ? THREE.NormalBlending : THREE.AdditiveBlending,
                toneMapped: false,
              });
              dynamic.add(new THREE.Mesh(geo, mat));
            }

            if (r.length >= 2) {
              const pts = r.map((idx) => new THREE.Vector3(xs[idx], yOf(Number(s.values[idx])), 0.03));
              const curve = new THREE.CatmullRomCurve3(pts, false, 'centripetal', 0.5);
              const tube = new THREE.Mesh(
                new THREE.TubeGeometry(curve, Math.min(320, Math.max(8, r.length * 3)), kind === 'area' ? 0.055 : 0.045, 6, false),
                new THREE.MeshBasicMaterial({
                  color: kind === 'area' ? bright : col,
                  transparent: true,
                  opacity: kind === 'area' ? 1 : 0.92,
                  depthWrite: false,
                  blending: light ? THREE.NormalBlending : THREE.AdditiveBlending,
                  toneMapped: false,
                })
              );
              dynamic.add(tube);
            }

            if (kind === 'area' && n <= 120 && r.length >= 1) {
              const mesh = new THREE.InstancedMesh(
                pointGeo,
                new THREE.MeshBasicMaterial({ color: bright, toneMapped: false }),
                r.length
              );
              mesh.frustumCulled = false;
              const dummy = new THREE.Object3D();
              r.forEach((idx, k) => {
                dummy.position.set(xs[idx], yOf(Number(s.values[idx])), 0.05);
                const scl = Math.max(0.72, Math.min(1.15, 26 / n));
                dummy.scale.setScalar(scl);
                dummy.quaternion.identity();
                dummy.updateMatrix();
                mesh.setMatrixAt(k, dummy.matrix);
              });
              mesh.instanceMatrix.needsUpdate = true;
              dynamic.add(mesh);
            }
          }
        }

        const axisTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => ({
          y: BASE + f * HEIGHT,
          value: lo + f * (hi - lo),
        }));
        const tickCount = Math.min(5, n);
        const xTicks: SeriesMeta['xTicks'] = [];
        for (let k = 0; k < tickCount; k += 1) {
          const idx = Math.round((k / Math.max(1, tickCount - 1)) * (n - 1));
          xTicks.push({ x: xs[idx], label: data.labels[idx] ?? '' });
        }
        const hoverW = Math.max((WORLD_WIDTH / Math.max(1, n - 1)) * 0.8, 0.12);
        hoverPlane.scale.set(hoverW, HEIGHT + 1.1, 0.05);
        hoverPlane.position.set(0, 0, 0.55);
        meta = { mode, xs, lo, hi, axisTicks, xTicks };
      }

      hoverPlane.visible = false;
      hoverIdx = -1;
      dirtyRef.current = true;
    };

    rebuildRef.current = build;
    build();

    // ---- camera ------------------------------------------------------------
    const size = { w: 1, h: 1 };
    let fit = 16;
    const bounds = { min: 8, max: 36 };
    const cam = { az: -0.26, pol: 1.16, dist: 16, look: new THREE.Vector3() };
    const goal = { az: -0.26, pol: 1.16, dist: 16, look: new THREE.Vector3() };
    const computeFit = (aspect: number): number =>
      clamp(10.4 / (Math.tan((FOV * Math.PI) / 360) * Math.max(0.55, aspect)), 11.5, 32);

    const layout = () => {
      const rect = wrap.getBoundingClientRect();
      const w = Math.max(180, Math.round(rect.width));
      const h = Math.max(140, Math.round(rect.height));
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
      bounds.min = fit * 0.5;
      bounds.max = fit * 1.7;
      if (oldFit > 0) {
        const k = fit / oldFit;
        goal.dist = clamp(goal.dist * k, bounds.min, bounds.max);
        cam.dist = clamp(cam.dist * k, bounds.min, bounds.max);
      }
      dirtyRef.current = true;
    };
    fit = computeFit(wrap.clientWidth / Math.max(1, wrap.clientHeight));
    goal.dist = fit;
    cam.dist = fit;
    layout();
    const ro = new ResizeObserver(() => layout());
    ro.observe(wrap);

    // ---- overlay (axis labels) ---------------------------------------------
    const octx = overlay.getContext('2d');
    const proj = new THREE.Vector3();
    const project = (x: number, y: number, z: number) => {
      proj.set(x, y, z).project(camera);
      return { x: (proj.x * 0.5 + 0.5) * size.w, y: (-proj.y * 0.5 + 0.5) * size.h, vis: proj.z > -1 && proj.z < 1 };
    };
    const pillBg: RGB = light
      ? [borderRgb[0] * 0.5 + bgRgb[0] * 0.5, borderRgb[1] * 0.5 + bgRgb[1] * 0.5, borderRgb[2] * 0.5 + bgRgb[2] * 0.5]
      : bgRgb;

    const drawOverlay = () => {
      if (!octx) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      octx.setTransform(dpr, 0, 0, dpr, 0, 0);
      octx.clearRect(0, 0, size.w, size.h);
      if (!meta) return;
      const W = size.w;
      const H = size.h;
      const { axisFormat: aFmt } = fmtRef.current;
      const fmt = (v: number) => {
        try {
          return aFmt ? aFmt(v) : compactNumber(v);
        } catch {
          return compactNumber(v);
        }
      };

      // y-axis values down the left edge
      octx.font = '500 9.5px "JetBrains Mono", monospace';
      octx.textBaseline = 'middle';
      octx.textAlign = 'right';
      for (const tick of meta.axisTicks) {
        const sp = project(-WORLD_WIDTH / 2 - 0.15, tick.y, 0.6);
        if (!sp.vis) continue;
        const label = fmt(tick.value);
        const tw = octx.measureText(label).width;
        const px = clamp(sp.x - 6, tw + 8, Math.min(W * 0.42, tw + 54));
        const py = clamp(sp.y, 11, H - 11);
        octx.fillStyle = rgbaStr(pillBg, light ? 0.82 : 0.55);
        roundRectPath(octx, px - tw - 4, py - 7, tw + 8, 14, 4);
        octx.fill();
        octx.fillStyle = rgbaStr(textDimRgb, light ? 0.95 : 0.9);
        octx.fillText(label, px, py + 0.5);
      }

      // x-axis labels under the floor
      if (W >= 240 && meta.xTicks.length > 0) {
        octx.textAlign = 'center';
        octx.font = '500 9px "JetBrains Mono", monospace';
        let lastRight = -999;
        for (const tick of meta.xTicks) {
          const sp = project(tick.x, BASE, 1.8);
          if (!sp.vis) continue;
          const label = tick.label;
          if (!label) continue;
          const tw = octx.measureText(label).width;
          const tx = clamp(sp.x, tw / 2 + 6, W - tw / 2 - 6);
          if (tx - tw / 2 < lastRight + 8) continue;
          lastRight = tx + tw / 2;
          const ty = clamp(sp.y + 14, 12, H - 8);
          octx.fillStyle = rgbaStr(pillBg, light ? 0.82 : 0.5);
          roundRectPath(octx, tx - tw / 2 - 4, ty - 7, tw + 8, 14, 4);
          octx.fill();
          octx.fillStyle = rgbaStr(textDimRgb, 0.86);
          octx.fillText(label, tx, ty + 0.5);
        }
      }
    };

    // ---- hover + pointer orbit ----------------------------------------------
    const pickIndex = (mx: number, my: number): number => {
      if (!meta || mx < 0 || my < 0 || mx > size.w || my > size.h) return -1;
      let best = -1;
      let bestDist = Infinity;
      for (let i = 0; i < meta.xs.length; i += 1) {
        const sp = project(meta.xs[i], 0, 0.35);
        if (!sp.vis) continue;
        const d = Math.abs(sp.x - mx);
        if (d < bestDist) {
          bestDist = d;
          best = i;
        }
      }
      const a = project(meta.xs[0], 0, 0.35);
      const b = project(meta.xs[1], 0, 0.35);
      const spacing = Math.abs(b.x - a.x);
      const threshold = Math.max(12, spacing * 0.72);
      return bestDist <= threshold ? best : -1;
    };

    const setHover = (idx: number, mx: number, my: number) => {
      if (idx < 0 || !meta) {
        if (hoverIdx !== -1) {
          hoverIdx = -1;
          hoverPlane.visible = false;
          dirtyRef.current = true;
        }
        setTip((prev) => (prev ? null : prev));
        return;
      }
      if (idx !== hoverIdx) {
        hoverIdx = idx;
        hoverPlane.visible = true;
        hoverPlane.position.x = meta.xs[idx];
        dirtyRef.current = true;
      }
      setTip((prev) => {
        const tipW = 200;
        const tipH = 92;
        const x = clamp(mx + 14, 8, Math.max(8, size.w - tipW - 8));
        const y = clamp(my + 14, 8, Math.max(8, size.h - tipH - 8));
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
          setTip(null);
          setHover(-1, mx, my);
        }
        if (drag.moved) {
          drag.lastX = e.clientX;
          drag.lastY = e.clientY;
          goal.az = clamp(goal.az - dx * 0.006, -1.15, 1.15);
          goal.pol = clamp(goal.pol - dy * 0.004, 0.62, 1.44);
          dirtyRef.current = true;
        }
        return;
      }
      if (e.pointerType && e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
      const idx = pickIndex(mx, my);
      setHover(idx, mx, my);
      canvas.style.cursor = idx >= 0 ? 'pointer' : 'grab';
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
      canvas.style.cursor = 'grab';
    };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY > 0 ? 1.08 : 0.93;
      goal.dist = clamp(goal.dist * factor, bounds.min, bounds.max);
      dirtyRef.current = true;
    };

    const onDblClick = () => {
      goal.az = -0.26;
      goal.pol = 1.16;
      goal.dist = fit;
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

    // ---- render loop ---------------------------------------------------------
    const clock = new THREE.Clock();
    let raf = 0;
    let first = true;
    const camOffset = new THREE.Vector3();

    const paint = (animate: boolean, dt: number) => {
      const t = animate ? clock.elapsedTime : 0;
      if (animate) {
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
        hoverMat.opacity = (light ? 0.07 : 0.09) + (light ? 0.035 : 0.045) * Math.sin(t * 3.2);
        rim.intensity = (light ? 3 : 16) * (1 + 0.08 * Math.sin(t * 1.7));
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
      rebuildRef.current = null;
      clearDynamic();
      unitBox.dispose();
      pointGeo.dispose();
      hoverMat.dispose();
      grid.dispose();
      floor.geometry.dispose();
      floorMat.dispose();
      floorAlpha.dispose();
      scene.environment = null;
      renderer.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [themeVersion]);

  // Rebuild geometry when the data changes.
  useEffect(() => {
    rebuildRef.current?.();
    dirtyRef.current = true;
  }, [dataKey, themeVersion]);

  useEffect(() => {
    dirtyRef.current = true;
  }, [reducedMotion]);

  const tipData = tip ? fmtRef.current : null;
  const tipRows = tip && tipData
    ? tipData.series.map((s) => {
        const raw = s.values[tip.idx];
        const num = Number(raw);
        const ok = raw !== null && raw !== undefined && Number.isFinite(num);
        let text = '—';
        if (ok) {
          try {
            text = tipData.valueFormat ? tipData.valueFormat(num) : compactNumber(num);
          } catch {
            text = compactNumber(num);
          }
        }
        return { key: s.key, name: s.name, color: s.color, text };
      })
    : [];
  const tipLabel = tip && tipData ? tipData.labels[tip.idx] ?? '' : '';

  return (
    <div ref={wrapRef} className="absolute inset-0 overflow-hidden" data-testid="series-3d-view">
      <canvas
        ref={canvasRef}
        role="img"
        aria-label={ariaLabel}
        className={`absolute inset-0 block h-full w-full transition-opacity duration-500${ready ? ' opacity-100' : ' opacity-0'}`}
        style={{ touchAction: 'pan-y', cursor: 'grab' }}
      />
      <canvas ref={overlayRef} aria-hidden="true" className="pointer-events-none absolute inset-0 z-10 block h-full w-full" />

      {tip && tipRows.length > 0 && (
        <div
          className="pointer-events-none absolute z-30 w-[200px] rounded-lg border p-2 text-left shadow-2xl backdrop-blur-xl"
          style={{
            left: tip.x,
            top: tip.y,
            borderColor: 'rgb(var(--color-border) / 0.8)',
            background: 'rgb(var(--color-elevated) / 0.92)',
            color: 'rgb(var(--gray-100))',
          }}
        >
          {tipLabel && (
            <div className="mb-1 truncate font-mono text-[10px] font-bold" style={{ color: 'rgb(var(--gray-50))' }}>
              {tipLabel}
            </div>
          )}
          <div className="space-y-0.5">
            {tipRows.map((row) => (
              <div key={row.key} className="flex items-center gap-1.5 font-mono text-[10px]">
                <span
                  aria-hidden="true"
                  className="h-2 w-2 shrink-0 rounded-sm"
                  style={{ background: row.color, boxShadow: `0 0 8px ${row.color}80` }}
                />
                <span className="min-w-0 flex-1 truncate" style={{ color: 'rgb(var(--gray-400))' }}>
                  {row.name}
                </span>
                <span className="shrink-0 font-semibold tabular-nums" style={{ color: 'rgb(var(--gray-50))' }}>
                  {row.text}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {tip && tipRows.length > 0 && (
        <span className="sr-only" aria-live="polite">
          {tipLabel}: {tipRows.map((r) => `${r.name} ${r.text}`).join(', ')}
        </span>
      )}

      {/* ready marker for assistive tech / tests */}
      <span className="sr-only" data-testid="series-3d-ready" data-ready={ready ? 'true' : 'false'}>
        {ready ? ariaLabel : ''}
      </span>
    </div>
  );
}

import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { clamp, readThemePalette, supportsWebGL, useReducedMotion, useThemeVersion } from '../fx/three/env';
import {
  addGlowSprite,
  createRenderer,
  damp,
  disposeTree,
  studioEnvTexture,
  toColor,
} from '../fx/three/core';

export interface AllocationSlice3D {
  name: string;
  value: number;
  color: string;
}

export interface AllocationDonut3DProps {
  data: AllocationSlice3D[];
  activeIndex?: number | null;
  onHoverIndex?: (index: number | null) => void;
  onError?: () => void;
}

interface TooltipState {
  name: string;
  value: number;
  pct: number;
  color: string;
  x: number;
  y: number;
}

const fmtMoney = (v: number) =>
  v.toLocaleString(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });

/**
 * Photorealistic 3D allocation donut: extruded beveled metal-glass slices on a
 * glowing holo pedestal. Drag to spin with inertia, hover a slice for the
 * tooltip (synced with the legend), click/hover the legend to highlight.
 * Static frame under reduced motion.
 */
export default function AllocationDonut3D({
  data,
  activeIndex = null,
  onHoverIndex,
  onError,
}: AllocationDonut3DProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [tooltip, setTooltip] = useState<TooltipState | null>(null);
  const [ready, setReady] = useState(false);

  const activeRef = useRef<number | null>(activeIndex);
  activeRef.current = activeIndex;
  const hoverCbRef = useRef(onHoverIndex);
  hoverCbRef.current = onHoverIndex;
  const errorRef = useRef(onError);
  errorRef.current = onError;
  const reducedMotion = useReducedMotion();
  const reducedRef = useRef(reducedMotion);
  reducedRef.current = reducedMotion;
  const themeVersion = useThemeVersion();
  const dirtyRef = useRef(true);
  const dataKey = data.map((d) => `${d.name}:${d.value.toFixed(2)}:${d.color}`).join('|');
  const sizeRef = useRef({ w: 0, h: 0 });
  const hoverIndexRef = useRef<number | null>(null);

  useEffect(() => {
    dirtyRef.current = true;
  }, [activeIndex, dataKey, reducedMotion]);

  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas || !supportsWebGL() || data.length === 0) {
      errorRef.current?.();
      return;
    }

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = createRenderer(canvas, { alpha: true, antialias: true });
      renderer.toneMappingExposure = 1.14;
    } catch {
      errorRef.current?.();
      return;
    }

    const palette = readThemePalette();
    const light = palette.light;
    const scene = new THREE.Scene();
    scene.environment = studioEnvTexture({
      accent: palette.accent,
      info: palette.info,
      purple: palette.purple,
      base: palette.base,
      light,
    });
    scene.environmentIntensity = light ? 0.7 : 1.0;

    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 40);
    camera.position.set(0, 5.25, 5.4);
    camera.lookAt(0, -0.08, 0);

    const rig = new THREE.Group();
    scene.add(rig);

    scene.add(new THREE.AmbientLight(0xffffff, light ? 0.65 : 0.42));
    const key = new THREE.DirectionalLight(0xffffff, light ? 2.1 : 2.9);
    key.position.set(4.5, 8, 5.5);
    scene.add(key);
    const rim = new THREE.DirectionalLight(toColor(palette.info), light ? 0.5 : 0.9);
    rim.position.set(-5, 3, -4);
    scene.add(rim);
    const centerLight = new THREE.PointLight(toColor(palette.accent), light ? 9 : 24, 16, 2);
    centerLight.position.set(0, 2.4, 0);
    scene.add(centerLight);

    // ---- slices ----------------------------------------------------------
    const total = data.reduce((sum, d) => sum + d.value, 0);
    const innerR = 0.98;
    const outerR = 1.72;
    const depth = 0.5;
    const gap = 0.055;
    let cursor = Math.PI / 2;

    interface SliceRuntime {
      mesh: THREE.Mesh;
      mat: THREE.MeshPhysicalMaterial;
      baseColor: THREE.Color;
      lift: number;
    }
    const slices: SliceRuntime[] = [];
    const pickables: THREE.Mesh[] = [];

    data.forEach((slice, i) => {
      const span = Math.max(0.02, (slice.value / total) * Math.PI * 2);
      const a0 = cursor + gap / 2;
      const a1 = cursor + span - gap / 2;
      cursor += span;
      const shape = new THREE.Shape();
      shape.absarc(0, 0, outerR, a0, a1, false);
      shape.absarc(0, 0, innerR, a1, a0, true);
      const geo = new THREE.ExtrudeGeometry(shape, {
        depth,
        bevelEnabled: true,
        bevelSegments: 4,
        bevelSize: 0.055,
        bevelThickness: 0.055,
        curveSegments: 32,
      });
      geo.translate(0, 0, -depth / 2);
      geo.rotateX(-Math.PI / 2);
      const baseColor = new THREE.Color(slice.color);
      const mat = new THREE.MeshPhysicalMaterial({
        color: baseColor.clone(),
        emissive: baseColor.clone().multiplyScalar(0.55),
        emissiveIntensity: 0.42,
        metalness: 0.55,
        roughness: 0.2,
        clearcoat: 1,
        clearcoatRoughness: 0.08,
        envMapIntensity: 1.45,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.userData.index = i;
      rig.add(mesh);
      slices.push({ mesh, mat, baseColor, lift: 0 });
      pickables.push(mesh);
    });

    // ---- holo pedestal ---------------------------------------------------
    const pedestal = new THREE.Group();
    pedestal.position.y = -depth / 2 - 0.12;
    const accentCol = toColor(palette.accent);
    const infoCol = toColor(palette.info);
    const outerTorus = new THREE.Mesh(
      new THREE.TorusGeometry(1.86, 0.018, 8, 140),
      new THREE.MeshStandardMaterial({
        color: infoCol.clone().multiplyScalar(0.45),
        emissive: infoCol,
        emissiveIntensity: light ? 0.8 : 1.2,
        metalness: 1,
        roughness: 0.2,
      })
    );
    outerTorus.rotation.x = Math.PI / 2;
    pedestal.add(outerTorus);
    const innerTorus = new THREE.Mesh(
      new THREE.TorusGeometry(0.95, 0.022, 8, 120),
      new THREE.MeshStandardMaterial({
        color: accentCol.clone().multiplyScalar(0.45),
        emissive: accentCol,
        emissiveIntensity: light ? 0.8 : 1.2,
        metalness: 1,
        roughness: 0.2,
      })
    );
    innerTorus.rotation.x = Math.PI / 2;
    pedestal.add(innerTorus);

    const floorRingA = new THREE.Mesh(
      new THREE.RingGeometry(2.04, 2.075, 140),
      new THREE.MeshBasicMaterial({
        color: accentCol,
        transparent: true,
        opacity: light ? 0.26 : 0.42,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        side: THREE.DoubleSide,
      })
    );
    floorRingA.rotation.x = -Math.PI / 2;
    floorRingA.position.y = -0.02;
    pedestal.add(floorRingA);
    const floorTicks = new THREE.Group();
    for (let i = 0; i < 36; i += 1) {
      const a = (i / 36) * Math.PI * 2;
      const tick = new THREE.Mesh(
        new THREE.BoxGeometry(i % 3 === 0 ? 0.13 : 0.06, 0.01, 0.022),
        new THREE.MeshBasicMaterial({
          color: i % 3 === 0 ? infoCol : accentCol,
          transparent: true,
          opacity: light ? 0.4 : 0.65,
          blending: THREE.AdditiveBlending,
          depthWrite: false,
        })
      );
      tick.position.set(Math.cos(a) * 2.2, -0.02, Math.sin(a) * 2.2);
      tick.rotation.y = -a;
      floorTicks.add(tick);
    }
    pedestal.add(floorTicks);
    const halo = addGlowSprite(pedestal, accentCol, 6.4, light ? 0.1 : 0.24);
    halo.position.y = 0.05;
    rig.add(pedestal);

    // ---- interaction state ----------------------------------------------
    let rotY = -0.5;
    let velY = 0;
    let dragging = false;
    let downX = 0;
    let downY = 0;
    let moved = 0;
    let lastX = 0;
    let lastT = 0;
    const raycaster = new THREE.Raycaster();
    const ndc = new THREE.Vector2();
    const pointer = { x: 0, y: 0 };

    const pickSlice = (clientX: number, clientY: number): number | null => {
      const rect = canvas.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return null;
      ndc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
      ndc.y = -((clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(ndc, camera);
      const hits = raycaster.intersectObjects(pickables, false);
      if (!hits.length) return null;
      const idx = hits[0].object.userData.index;
      return typeof idx === 'number' ? idx : null;
    };

    const setHover = (idx: number | null) => {
      if (hoverIndexRef.current === idx) return;
      hoverIndexRef.current = idx;
      hoverCbRef.current?.(idx);
      dirtyRef.current = true;
    };

    const onPointerDown = (e: PointerEvent) => {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      dragging = true;
      moved = 0;
      lastX = e.clientX;
      lastT = performance.now();
      downX = e.clientX;
      downY = e.clientY;
      velY = 0;
      try {
        canvas.setPointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
      canvas.style.cursor = 'grabbing';
      setTooltip(null);
      setHover(null);
    };

    const onPointerMove = (e: PointerEvent) => {
      const rect = wrap.getBoundingClientRect();
      if (dragging) {
        const now = performance.now();
        const dx = e.clientX - lastX;
        const dtMs = Math.max(1, now - lastT);
        lastX = e.clientX;
        lastT = now;
        moved += Math.abs(e.clientX - downX) + Math.abs(e.clientY - downY) - Math.abs(lastX - downX);
        rotY += dx * 0.0095;
        velY = clamp((dx * 0.0095) / (dtMs / 16.67), -0.3, 0.3);
        dirtyRef.current = true;
        return;
      }
      if (e.pointerType && e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
      const idx = pickSlice(e.clientX, e.clientY);
      setHover(idx);
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      if (idx == null) {
        setTooltip((prev) => (prev ? null : prev));
        canvas.style.cursor = 'grab';
        return;
      }
      canvas.style.cursor = 'pointer';
      const slice = data[idx];
      const pct = total > 0 ? (slice.value / total) * 100 : 0;
      const tipW = 176;
      const tipH = 66;
      const x = clamp(mx + 12, 4, Math.max(4, rect.width - tipW - 4));
      const y = clamp(my + 12, 4, Math.max(4, rect.height - tipH - 4));
      setTooltip({ name: slice.name, value: slice.value, pct, color: slice.color, x, y });
    };

    const onPointerUp = (e: PointerEvent) => {
      if (!dragging) return;
      dragging = false;
      try {
        canvas.releasePointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
      const dist = Math.hypot(e.clientX - downX, e.clientY - downY);
      canvas.style.cursor = dist < 4 ? 'grab' : 'grab';
      dirtyRef.current = true;
    };

    const onPointerLeave = () => {
      if (dragging) return;
      setHover(null);
      setTooltip((prev) => (prev ? null : prev));
      canvas.style.cursor = 'grab';
    };

    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerup', onPointerUp);
    canvas.addEventListener('pointercancel', onPointerUp);
    canvas.addEventListener('pointerleave', onPointerLeave);

    // ---- sizing ----------------------------------------------------------
    const layout = () => {
      const rect = wrap.getBoundingClientRect();
      const w = Math.max(120, Math.round(rect.width));
      const h = Math.max(120, Math.round(rect.height));
      renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      sizeRef.current = { w, h };
      dirtyRef.current = true;
    };
    layout();
    const ro = new ResizeObserver(() => layout());
    ro.observe(wrap);

    let visible = true;
    const io = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry) visible = entry.isIntersecting;
      },
      { threshold: 0.01 }
    );
    io.observe(wrap);

    const onLost = (event: Event) => {
      event.preventDefault();
      errorRef.current?.();
    };
    canvas.addEventListener('webglcontextlost', onLost);

    // ---- render loop -----------------------------------------------------
    const clock = new THREE.Clock();
    let raf = 0;
    let first = true;

    const renderFrame = (dt: number) => {
      const t = clock.elapsedTime;
      const animate = !reducedRef.current;
      const d = animate ? dt : 0;

      if (animate) {
        if (!dragging) {
          rotY += velY + d * 0.24;
          velY *= Math.exp(-d * 2.2);
        }
        pointer.x = 0;
        pointer.y = 0;
      }
      rig.rotation.y = rotY;

      const active = hoverIndexRef.current ?? activeRef.current;
      for (let i = 0; i < slices.length; i += 1) {
        const s = slices[i];
        const targetLift = i === active ? 0.17 : 0;
        s.lift = animate ? damp(s.lift, targetLift, 9, d) : targetLift;
        s.mesh.position.y = s.lift;
        const targetEmissive = i === active ? 0.95 : 0.42;
        s.mat.emissiveIntensity = animate ? damp(s.mat.emissiveIntensity, targetEmissive, 8, d) : targetEmissive;
        s.mat.color.copy(s.baseColor);
      }

      if (animate) {
        floorTicks.rotation.y = t * 0.16;
        outerTorus.rotation.z = t * 0.2;
        innerTorus.rotation.z = -t * 0.3;
        (halo.material as THREE.SpriteMaterial).opacity = (light ? 0.09 : 0.22) + 0.04 * Math.sin(t * 1.7);
        pedestal.position.y = -depth / 2 - 0.12 + Math.sin(t * 0.9) * 0.02;
      }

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
      renderFrame(dt);
    };
    dirtyRef.current = true;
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
      canvas.removeEventListener('webglcontextlost', onLost);
      disposeTree(rig);
      renderer.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [themeVersion, dataKey]);

  return (
    <div ref={wrapRef} className="absolute inset-0 h-full w-full" data-testid="allocation-donut-3d">
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        className={`h-full w-full transition-opacity duration-500 ${ready ? 'opacity-100' : 'opacity-0'}`}
        style={{ touchAction: 'pan-y', cursor: 'grab' }}
      />
      {tooltip && (
        <div
          className="pointer-events-none absolute z-30 w-[176px] rounded-xl border border-border/80 bg-surface/95 p-2 text-left shadow-2xl backdrop-blur-xl"
          style={{ left: tooltip.x, top: tooltip.y }}
        >
          <div className="flex items-center gap-1.5">
            <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: tooltip.color }} aria-hidden="true" />
            <span className="truncate font-display text-[11px] font-semibold text-gray-100">{tooltip.name}</span>
          </div>
          <div className="mt-1 flex items-baseline justify-between gap-2 font-mono text-[10px]">
            <span className="tabular-nums text-gray-200">{fmtMoney(tooltip.value)}</span>
            <span className="font-semibold tabular-nums" style={{ color: tooltip.color }}>
              {tooltip.pct.toFixed(1)}%
            </span>
          </div>
        </div>
      )}
    </div>
  );
}

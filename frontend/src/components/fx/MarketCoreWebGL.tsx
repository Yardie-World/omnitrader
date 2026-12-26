import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { clsx } from 'clsx';
import { clamp, readThemePalette, supportsWebGL, useReducedMotion, useThemeVersion } from './three/env';
import {
  addGlowSprite,
  createRenderer,
  damp,
  disposeTree,
  flareTexture,
  glowTexture,
  studioEnvTexture,
  toColor,
} from './three/core';

interface MarketCoreWebGLProps {
  labels?: string[];
  className?: string;
  onError?: () => void;
}

/**
 * Photorealistic WebGL market core: a glazed liquid-metal sphere with an
 * energized icosahedron inside, three metallic gyroscope rings carrying neon
 * gems, a holographic pedestal and orbiting dust. Drag to spin with inertia;
 * eases back to an idle gyro rotation. Static under reduced motion.
 */
export default function MarketCoreWebGL({
  labels = ['EQUITIES', 'FX', 'CRYPTO', 'MACRO'],
  className,
  onError,
}: MarketCoreWebGLProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [ready, setReady] = useState(false);
  const themeVersion = useThemeVersion();
  const reducedMotion = useReducedMotion();
  const reducedRef = useRef(reducedMotion);
  reducedRef.current = reducedMotion;
  const errorRef = useRef(onError);
  errorRef.current = onError;

  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas || !supportsWebGL()) {
      errorRef.current?.();
      return;
    }

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = createRenderer(canvas, { alpha: true, antialias: true });
      renderer.toneMappingExposure = 1.2;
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
    scene.environmentIntensity = light ? 0.75 : 1.05;

    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 60);
    camera.position.set(0, 0.9, 7.2);
    camera.lookAt(0, -0.05, 0);

    const rig = new THREE.Group();
    scene.add(rig);

    // ---- lights ----------------------------------------------------------
    scene.add(new THREE.AmbientLight(0xffffff, light ? 0.55 : 0.3));
    const key = new THREE.DirectionalLight(0xffffff, light ? 2.0 : 2.8);
    key.position.set(3.5, 4.5, 6.5);
    scene.add(key);
    const accentLight = new THREE.PointLight(toColor(palette.accent), light ? 9 : 22, 20, 2);
    accentLight.position.set(0, 0.2, 1.4);
    scene.add(accentLight);
    const purpleLight = new THREE.PointLight(toColor(palette.purple), light ? 10 : 20, 20, 2);
    purpleLight.position.set(-3.2, 1.8, 2.2);
    scene.add(purpleLight);
    const infoLight = new THREE.PointLight(toColor(palette.info), light ? 8 : 16, 20, 2);
    infoLight.position.set(3.2, -1.2, 2.6);
    scene.add(infoLight);

    // ---- shared geometries ----------------------------------------------
    const sphereGeo = new THREE.SphereGeometry(1, 48, 36);
    const ringGeo = new THREE.TorusGeometry(1, 0.012, 10, 128);
    const gemGeo = new THREE.SphereGeometry(1, 20, 16);

    // ---- glazed core sphere + inner plasma ------------------------------
    const accentCol = toColor(palette.accent);
    const infoCol = toColor(palette.info);
    const purpleCol = toColor(palette.purple);

    const coreMat = new THREE.MeshPhysicalMaterial({
      color: accentCol.clone().multiplyScalar(light ? 0.55 : 0.3),
      emissive: accentCol.clone().multiplyScalar(light ? 0.18 : 0.28),
      emissiveIntensity: light ? 0.6 : 0.95,
      metalness: 0.82,
      roughness: 0.07,
      clearcoat: 1,
      clearcoatRoughness: 0.04,
      iridescence: 0.9,
      iridescenceIOR: 1.5,
      iridescenceThicknessRange: [120, 420],
      envMapIntensity: light ? 1.2 : 1.7,
      transparent: true,
      opacity: 0.93,
    });
    const coreShell = new THREE.Mesh(sphereGeo, coreMat);
    coreShell.scale.setScalar(0.92);
    rig.add(coreShell);

    const plasmaMat = new THREE.MeshStandardMaterial({
      color: accentCol.clone().lerp(new THREE.Color(0xffffff), 0.25),
      emissive: accentCol,
      emissiveIntensity: 2.6,
      metalness: 0.35,
      roughness: 0.25,
      flatShading: true,
    });
    const plasma = new THREE.Mesh(new THREE.IcosahedronGeometry(0.6, 1), plasmaMat);
    rig.add(plasma);

    const wireMat = new THREE.MeshBasicMaterial({
      color: infoCol,
      wireframe: true,
      transparent: true,
      opacity: light ? 0.22 : 0.18,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const wireShell = new THREE.Mesh(new THREE.IcosahedronGeometry(1.03, 1), wireMat);
    rig.add(wireShell);

    // additive bloom imitation
    const coreHalo = addGlowSprite(rig, accentCol, 4.4, light ? 0.2 : 0.42);
    const coreFlare = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: flareTexture(),
        color: light ? accentCol : accentCol.clone().lerp(new THREE.Color(0xffffff), 0.35),
        transparent: true,
        opacity: light ? 0.35 : 0.7,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      })
    );
    coreFlare.scale.setScalar(5.6);
    rig.add(coreFlare);

    // ---- gyroscope rings with glowing gems ------------------------------
    interface RingRuntime {
      group: THREE.Group;
      speed: number;
      phase: number;
      axis: 'x' | 'y' | 'z';
    }
    const ringDefs = [
      { r: 1.44, col: accentCol, axis: 'y' as const, tilt: 1.12, speed: 0.6, phase: 0.2 },
      { r: 1.62, col: infoCol, axis: 'x' as const, tilt: 0.85, speed: 0.42, phase: 1.7 },
      { r: 1.8, col: purpleCol, axis: 'z' as const, tilt: 0.6, speed: 0.32, phase: 3.1 },
    ];
    const rings: RingRuntime[] = [];
    ringDefs.forEach((def, idx) => {
      const group = new THREE.Group();
      group.rotation.x = def.tilt * (idx % 2 === 0 ? 1 : -0.6);
      group.rotation.z = idx * 0.55;
      const mat = new THREE.MeshStandardMaterial({
        color: def.col.clone().multiplyScalar(0.45),
        emissive: def.col,
        emissiveIntensity: light ? 0.9 : 1.35,
        metalness: 1,
        roughness: 0.16,
        envMapIntensity: 1.6,
      });
      const torus = new THREE.Mesh(ringGeo, mat);
      torus.scale.set(def.r, def.r, def.r);
      group.add(torus);
      // bright partial arc for a sci-fi instrument feel
      if (idx === 0) {
        const arcMat = new THREE.MeshStandardMaterial({
          color: 0xffffff,
          emissive: def.col,
          emissiveIntensity: 2.0,
          metalness: 0.5,
          roughness: 0.2,
        });
        const arc = new THREE.Mesh(new THREE.TorusGeometry(def.r, 0.052, 8, 48, Math.PI * 0.42), arcMat);
        group.add(arc);
      }
      // gem on the ring
      const gemMat = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        emissive: def.col,
        emissiveIntensity: 2.4,
        metalness: 0.3,
        roughness: 0.15,
      });
      const gem = new THREE.Mesh(gemGeo, gemMat);
      gem.scale.setScalar(0.085);
      gem.position.set(def.r, 0, 0);
      group.add(gem);
      addGlowSprite(gem, def.col, 0.85, light ? 0.45 : 0.8);
      rig.add(group);
      rings.push({ group, speed: def.speed, phase: def.phase, axis: def.axis });
    });

    // ---- holographic pedestal --------------------------------------------
    const pedestal = new THREE.Group();
    pedestal.position.y = -1.55;
    const ringMatA = new THREE.MeshBasicMaterial({
      color: accentCol,
      transparent: true,
      opacity: light ? 0.35 : 0.5,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
    const pedestalRingA = new THREE.Mesh(new THREE.RingGeometry(1.45, 1.49, 96), ringMatA);
    pedestalRingA.rotation.x = -Math.PI / 2;
    pedestal.add(pedestalRingA);
    const pedestalRingB = new THREE.Mesh(
      new THREE.RingGeometry(1.82, 1.86, 96),
      new THREE.MeshBasicMaterial({
        color: infoCol,
        transparent: true,
        opacity: light ? 0.28 : 0.42,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        side: THREE.DoubleSide,
      })
    );
    pedestalRingB.rotation.x = -Math.PI / 2;
    pedestal.add(pedestalRingB);
    const pedestalTicks = new THREE.Group();
    for (let i = 0; i < 24; i += 1) {
      const a = (i / 24) * Math.PI * 2;
      const tick = new THREE.Mesh(
        new THREE.BoxGeometry(i % 3 === 0 ? 0.12 : 0.06, 0.012, 0.02),
        new THREE.MeshBasicMaterial({
          color: i % 3 === 0 ? purpleCol : infoCol,
          transparent: true,
          opacity: light ? 0.45 : 0.7,
          blending: THREE.AdditiveBlending,
          depthWrite: false,
        })
      );
      tick.position.set(Math.cos(a) * 1.64, 0, Math.sin(a) * 1.64);
      tick.rotation.y = -a;
      pedestalTicks.add(tick);
    }
    pedestal.add(pedestalTicks);
    const pedestalGlow = addGlowSprite(pedestal, accentCol, 4.6, light ? 0.12 : 0.26);
    pedestalGlow.position.y = 0.05;
    rig.add(pedestal);

    // ---- orbiting dust ---------------------------------------------------
    const dustCount = 42;
    const dustPos = new Float32Array(dustCount * 3);
    const dustCol = new Float32Array(dustCount * 3);
    for (let i = 0; i < dustCount; i += 1) {
      const a = Math.random() * Math.PI * 2;
      const r = 1.95 + Math.random() * 0.75;
      dustPos[i * 3] = Math.cos(a) * r;
      dustPos[i * 3 + 1] = (Math.random() - 0.5) * 2.4;
      dustPos[i * 3 + 2] = Math.sin(a) * r;
      const tint = i % 3 === 0 ? accentCol : i % 3 === 1 ? infoCol : purpleCol;
      const c = tint.clone().multiplyScalar(0.45 + Math.random() * 0.55);
      dustCol[i * 3] = c.r;
      dustCol[i * 3 + 1] = c.g;
      dustCol[i * 3 + 2] = c.b;
    }
    const dustGeo = new THREE.BufferGeometry();
    dustGeo.setAttribute('position', new THREE.BufferAttribute(dustPos, 3));
    dustGeo.setAttribute('color', new THREE.BufferAttribute(dustCol, 3));
    const dust = new THREE.Points(
      dustGeo,
      new THREE.PointsMaterial({
        map: glowTexture(),
        size: 0.1,
        sizeAttenuation: true,
        vertexColors: true,
        transparent: true,
        opacity: light ? 0.55 : 0.85,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      })
    );
    rig.add(dust);

    // ---- state / interaction ---------------------------------------------
    const reducedRefLocal = reducedRef;
    let rotY = -0.35;
    let rotX = 0.16;
    let velY = 0;
    let velX = 0;
    let dragging = false;
    let lastX = 0;
    let lastY = 0;
    const pointer = { x: 0, y: 0, tx: 0, ty: 0 };
    let dirty = true;

    const onPointerDown = (e: PointerEvent) => {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      dragging = true;
      lastX = e.clientX;
      lastY = e.clientY;
      velY = 0;
      velX = 0;
      try {
        canvas.setPointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
      canvas.style.cursor = 'grabbing';
    };
    const onPointerMove = (e: PointerEvent) => {
      const rect = wrap.getBoundingClientRect();
      if (dragging) {
        const dx = e.clientX - lastX;
        const dy = e.clientY - lastY;
        lastX = e.clientX;
        lastY = e.clientY;
        rotY += dx * 0.0085;
        rotX = clamp(rotX + dy * 0.006, -0.85, 0.85);
        velY = dx * 0.0085 * 0.35;
        velX = dy * 0.006 * 0.35;
        dirty = true;
        return;
      }
      if (e.pointerType === 'mouse') {
        pointer.tx = clamp(((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1, -1, 1);
        pointer.ty = clamp(((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1, -1, 1);
      }
    };
    const onPointerUp = (e: PointerEvent) => {
      if (!dragging) return;
      dragging = false;
      try {
        canvas.releasePointerCapture(e.pointerId);
      } catch {
        /* ignore */
      }
      canvas.style.cursor = 'grab';
      dirty = true;
    };
    const onPointerLeave = () => {
      pointer.tx = 0;
      pointer.ty = 0;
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
      dirty = true;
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
      const animate = !reducedRefLocal.current;
      const d = animate ? dt : 0;

      if (!dragging && animate) {
        rotY += velY + d * 0.22;
        rotX += velX;
        velY *= Math.exp(-d * 2.6);
        velX *= Math.exp(-d * 2.6);
      }
      if (!dragging) {
        const k = 1 - Math.exp(-d * 2.2);
        pointer.x += (pointer.tx - pointer.x) * k;
        pointer.y += (pointer.ty - pointer.y) * k;
        if (animate) {
          const targetX = 0.16 + pointer.y * 0.22;
          rotX = damp(rotX, targetX, 2.4, d);
        } else {
          velX = 0;
          velY = 0;
        }
      }
      rig.rotation.y = rotY + pointer.x * 0.08;
      rig.rotation.x = rotX;

      if (animate) {
        plasma.rotation.y = t * 0.45;
        plasma.rotation.x = t * 0.22;
        wireShell.rotation.y = -t * 0.3;
        wireShell.rotation.x = t * 0.16;
        const pulse = 1 + 0.06 * Math.sin(t * 2.3);
        plasma.scale.setScalar(pulse);
        (coreHalo.material as THREE.SpriteMaterial).opacity = (light ? 0.19 : 0.4) + 0.06 * Math.sin(t * 2.1);
        coreFlare.material.rotation = t * 0.12;
        (coreFlare.material as THREE.SpriteMaterial).opacity = (light ? 0.32 : 0.64) + 0.08 * Math.sin(t * 1.8 + 0.6);
        accentLight.intensity = (light ? 9 : 22) + 4 * Math.sin(t * 2.1);

        for (const r of rings) {
          const angle = r.phase + t * r.speed;
          r.group.rotation[r.axis] = angle;
        }
        pedestalRingB.rotation.z = t * 0.35;
        pedestalRingA.rotation.z = -t * 0.22;
        pedestalTicks.rotation.y = t * 0.2;
        dust.rotation.y = t * 0.16;
        dust.rotation.x = Math.sin(t * 0.3) * 0.08;
        pedestalGlow.material.opacity = (light ? 0.11 : 0.24) + 0.04 * Math.sin(t * 1.6);
      }

      renderer.render(scene, camera);
      if (first) {
        first = false;
        setReady(true);
      }
    };

    const frame = () => {
      raf = requestAnimationFrame(frame);
      const animate = !reducedRefLocal.current;
      if (!animate && !dirty) return;
      if (!visible || document.hidden) return;
      const dt = Math.min(0.05, clock.getDelta());
      if (!animate) {
        clock.getDelta();
        dirty = false;
      }
      renderFrame(dt);
    };
    raf = requestAnimationFrame(frame);
    dirty = true;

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
  }, [themeVersion]);

  return (
    <div ref={wrapRef} className={clsx('core-stage core-stage--3d', className)} aria-hidden="true">
      <canvas ref={canvasRef} className={`core-canvas${ready ? ' is-ready' : ''}`} />
      {labels.slice(0, 4).map((label, i) => (
        <span key={`${label}-${i}`} className={`core-label core-label--${i + 1}`}>
          {label}
        </span>
      ))}
    </div>
  );
}

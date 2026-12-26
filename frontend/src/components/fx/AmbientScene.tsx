import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import {
  clamp,
  readThemePalette,
  supportsWebGL,
  useReducedMotion,
  useThemeVersion,
  type RGB,
} from './three/env';
import { addGlowSprite, createRenderer, disposeTree, glowTexture, studioEnvTexture, toColor } from './three/core';

/**
 * Whole-system photorealistic WebGL backdrop rendered inside ``.app-bg``.
 *
 * Float-glazed liquid-metal orbs (studio softbox reflections), thin gyro
 * rings, and drifting luminous dust sit behind the blurred glass panels.
 * Subtle pointer parallax; static single frame under reduced motion; pauses
 * when the tab is hidden. Falls back to the CSS-only backdrop on failure.
 */

interface OrbSpec {
  rgb: RGB;
  xf: number;
  yf: number;
  z: number;
  radiusF: number;
  glowOpacity: number;
  ring?: boolean;
  phase: number;
}

export default function AmbientScene() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [ready, setReady] = useState(false);
  const themeVersion = useThemeVersion();
  const reducedMotion = useReducedMotion();
  const reducedRef = useRef(reducedMotion);
  reducedRef.current = reducedMotion;
  const paintRef = useRef<() => void>(() => {});

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !supportsWebGL()) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = createRenderer(canvas, { alpha: true, antialias: true });
      renderer.setPixelRatio(Math.min(1.6, window.devicePixelRatio || 1));
    } catch {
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
    scene.environmentIntensity = light ? 0.6 : 0.85;

    const camera = new THREE.PerspectiveCamera(46, 1, 0.1, 100);
    camera.position.set(0, 0.6, 11);
    camera.lookAt(0, 0, 0);

    const root = new THREE.Group();
    scene.add(root);

    // ---- studio lighting -------------------------------------------------
    scene.add(new THREE.AmbientLight(0xffffff, light ? 0.55 : 0.28));
    const key = new THREE.DirectionalLight(0xffffff, light ? 1.6 : 2.4);
    key.position.set(5, 7, 9);
    scene.add(key);
    const rimAccent = new THREE.PointLight(toColor(palette.accent), light ? 20 : 55, 40, 2);
    rimAccent.position.set(-7, 4.5, 4);
    scene.add(rimAccent);
    const rimPurple = new THREE.PointLight(toColor(palette.purple), light ? 16 : 45, 40, 2);
    rimPurple.position.set(8, 2.5, 3);
    scene.add(rimPurple);

    // ---- luminous dust ---------------------------------------------------
    const dustCount = 240;
    const dustPos = new Float32Array(dustCount * 3);
    const dustCol = new Float32Array(dustCount * 3);
    const dustTints = [palette.accent, palette.info, palette.purple, palette.gray50];
    for (let i = 0; i < dustCount; i += 1) {
      dustPos[i * 3] = (Math.random() - 0.5) * 30;
      dustPos[i * 3 + 1] = (Math.random() - 0.5) * 17;
      dustPos[i * 3 + 2] = -11 + Math.random() * 16;
      const tint = dustTints[i % dustTints.length];
      const b = 0.25 + Math.random() * 0.65;
      const c = toColor(tint, b);
      dustCol[i * 3] = c.r;
      dustCol[i * 3 + 1] = c.g;
      dustCol[i * 3 + 2] = c.b;
    }
    const dustGeo = new THREE.BufferGeometry();
    dustGeo.setAttribute('position', new THREE.BufferAttribute(dustPos, 3));
    dustGeo.setAttribute('color', new THREE.BufferAttribute(dustCol, 3));
    const dustMat = new THREE.PointsMaterial({
      map: glowTexture(),
      size: 0.115,
      sizeAttenuation: true,
      vertexColors: true,
      transparent: true,
      opacity: light ? 0.45 : 0.8,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const dust = new THREE.Points(dustGeo, dustMat);
    root.add(dust);

    // ---- photoreal glossy orbs ------------------------------------------
    const sphereGeo = new THREE.SphereGeometry(1, 64, 48);
    const ringGeo = new THREE.TorusGeometry(1.62, 0.022, 10, 140);
    const orbSpecs: OrbSpec[] = [
      { rgb: palette.accent, xf: -0.72, yf: 0.52, z: -2.4, radiusF: 0.31, glowOpacity: light ? 0.12 : 0.3, ring: true, phase: 0.2 },
      { rgb: palette.purple, xf: 0.78, yf: 0.38, z: -3.8, radiusF: 0.25, glowOpacity: light ? 0.1 : 0.26, ring: true, phase: 2.1 },
      { rgb: palette.info, xf: 0.36, yf: -0.66, z: -5.2, radiusF: 0.19, glowOpacity: light ? 0.08 : 0.22, phase: 4.2 },
    ];

    interface OrbRuntime {
      group: THREE.Group;
      mesh: THREE.Mesh;
      ring?: THREE.Mesh;
      halo: THREE.Sprite;
      spec: OrbSpec;
      base: THREE.Vector3;
      radius: number;
    }
    const orbs: OrbRuntime[] = [];

    for (const spec of orbSpecs) {
      const group = new THREE.Group();
      const col = toColor(spec.rgb);
      const material = new THREE.MeshPhysicalMaterial({
        color: col.clone().multiplyScalar(light ? 0.62 : 0.42),
        emissive: col.clone().multiplyScalar(light ? 0.12 : 0.22),
        emissiveIntensity: light ? 0.5 : 0.85,
        metalness: 0.9,
        roughness: 0.16,
        clearcoat: 1,
        clearcoatRoughness: 0.06,
        iridescence: 0.85,
        iridescenceIOR: 1.55,
        iridescenceThicknessRange: [140, 460],
        envMapIntensity: light ? 1.0 : 1.35,
      });
      const mesh = new THREE.Mesh(sphereGeo, material);
      group.add(mesh);

      let ring: THREE.Mesh | undefined;
      if (spec.ring) {
        const ringMat = new THREE.MeshStandardMaterial({
          color: col.clone().multiplyScalar(0.4),
          emissive: col,
          emissiveIntensity: light ? 0.65 : 1.1,
          metalness: 1,
          roughness: 0.2,
          transparent: true,
          opacity: light ? 0.55 : 0.75,
          envMapIntensity: 1.4,
        });
        ring = new THREE.Mesh(ringGeo, ringMat);
        ring.rotation.set(1.12, 0.2, 0.32);
        group.add(ring);
      }

      const halo = addGlowSprite(group, col, 4.4, spec.glowOpacity);
      halo.position.set(0, 0, -0.2);

      root.add(group);
      orbs.push({ group, mesh, ring, halo, spec, base: new THREE.Vector3(), radius: 1 });
    }

    // Soft ambient aurora blob far behind everything.
    const backdrop = addGlowSprite(
      root,
      toColor(palette.info),
      22,
      light ? 0.05 : 0.12
    );
    backdrop.position.set(0, -1.5, -9);

    // ---- layout (aspect aware) ------------------------------------------
    const pointer = { x: 0, y: 0 };
    const camBase = new THREE.Vector3(0, 0.6, 11);
    const look = new THREE.Vector3(0, 0, 0);
    let forceRedraw = true;

    const layout = () => {
      const w = Math.max(1, window.innerWidth);
      const h = Math.max(1, window.innerHeight);
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      const halfH = Math.tan((camera.fov * Math.PI) / 360) * camBase.z;
      const halfW = halfH * camera.aspect;
      for (const orb of orbs) {
        const s = orb.spec;
        orb.radius = halfH * s.radiusF * clamp(halfW / 6.5, 0.62, 1.05);
        orb.base.set(halfW * s.xf, halfH * s.yf, s.z);
        orb.group.position.copy(orb.base);
        orb.mesh.scale.setScalar(orb.radius);
        if (orb.ring) orb.ring.scale.setScalar(orb.radius);
        orb.halo.scale.setScalar(orb.radius * 4.4);
      }
      forceRedraw = true;
    };
    layout();

    // ---- interaction / sizing -------------------------------------------
    const onPointer = (e: PointerEvent) => {
      if (e.pointerType !== 'mouse') return;
      pointer.x = (e.clientX / Math.max(1, window.innerWidth)) * 2 - 1;
      pointer.y = (e.clientY / Math.max(1, window.innerHeight)) * 2 - 1;
    };
    window.addEventListener('pointermove', onPointer, { passive: true });
    window.addEventListener('resize', layout);

    const clock = new THREE.Clock();
    const cur = { x: 0, y: 0, tx: 0, ty: 0 };
    const renderOnce = () => {
      renderer.render(scene, camera);
    };
    paintRef.current = () => {
      renderOnce();
    };

    let raf = 0;
    let lastReduced = false;
    let first = true;

    const frame = () => {
      raf = requestAnimationFrame(frame);
      const reduced = reducedRef.current;
      if (reduced) {
        if (!lastReduced || forceRedraw) {
          lastReduced = true;
          forceRedraw = false;
          renderOnce();
        }
        return;
      }
      lastReduced = false;
      if (document.hidden) return;

      const dt = Math.min(0.05, clock.getDelta());
      const t = clock.elapsedTime;
      const k = 1 - Math.exp(-dt * 2.4);
      cur.x += (pointer.x - cur.x) * k;
      cur.y += (pointer.y - cur.y) * k;
      camera.position.set(camBase.x + cur.x * 0.55, camBase.y - cur.y * 0.34, camBase.z + Math.abs(cur.x) * 0.15);
      look.set(cur.x * 0.12, -cur.y * 0.1, 0);
      camera.lookAt(look);

      for (const orb of orbs) {
        const s = orb.spec;
        orb.group.position.y = orb.base.y + Math.sin(t * 0.32 + s.phase) * 0.22;
        orb.group.position.x = orb.base.x + Math.cos(t * 0.2 + s.phase) * 0.18;
        orb.mesh.rotation.y = t * 0.07 + s.phase;
        orb.mesh.rotation.x = Math.sin(t * 0.11 + s.phase) * 0.16;
        if (orb.ring) {
          orb.ring.rotation.z = 0.32 + t * 0.085;
          orb.ring.rotation.y = 0.2 + Math.sin(t * 0.16 + s.phase) * 0.25;
        }
        const pulse = 0.86 + 0.14 * Math.sin(t * 0.7 + s.phase);
        (orb.halo.material as THREE.SpriteMaterial).opacity = s.glowOpacity * pulse;
      }
      dust.rotation.y = t * 0.016;
      dust.rotation.x = Math.sin(t * 0.05) * 0.04;
      dust.position.y = Math.sin(t * 0.13) * 0.35;

      renderOnce();
      if (first) {
        first = false;
        setReady(true);
      }
    };
    raf = requestAnimationFrame(frame);

    // First paint even in reduced motion (so the fade-in still happens).
    if (reducedRef.current) {
      renderOnce();
      setReady(true);
    }

    const onLost = (event: Event) => {
      event.preventDefault();
      setReady(false);
    };
    canvas.addEventListener('webglcontextlost', onLost);

    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('pointermove', onPointer);
      window.removeEventListener('resize', layout);
      canvas.removeEventListener('webglcontextlost', onLost);
      paintRef.current = () => {};
      disposeTree(root);
      sphereGeo.dispose();
      ringGeo.dispose();
      renderer.dispose();
    };
  }, [themeVersion]);

  // Re-render one static frame when the user flips reduced motion on.
  useEffect(() => {
    if (reducedMotion) paintRef.current();
  }, [reducedMotion]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className={`app-bg-webgl${ready ? ' is-ready' : ''}`}
      data-testid="ambient-3d"
    />
  );
}

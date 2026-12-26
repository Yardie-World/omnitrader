import * as THREE from 'three';
import { parseCssColor, type RGB } from './env';

/**
 * Shared three.js helpers for the photorealistic 3D scenes.
 * Kept engine-only so it is split into the lazy 3D chunk.
 */

export function toColor(rgb: RGB, intensity = 1): THREE.Color {
  // RGB values come from CSS variables (sRGB); convert into linear working space.
  const c = new THREE.Color().setRGB(
    Math.min(1, (rgb[0] / 255) * intensity),
    Math.min(1, (rgb[1] / 255) * intensity),
    Math.min(1, (rgb[2] / 255) * intensity),
    THREE.SRGBColorSpace
  );
  return c;
}

export function cssColor(raw: string, fallback: RGB): THREE.Color {
  return toColor(parseCssColor(raw, fallback));
}

let glossTexture: THREE.CanvasTexture | null = null;

/**
 * Soft radial glow sprite/texture used for additive halos, particles and
 * emissive bloom imitation. Cached module-wide across scene rebuilds.
 */
export function glowTexture(): THREE.CanvasTexture {
  if (glossTexture) return glossTexture;
  const size = 128;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    g.addColorStop(0, 'rgba(255,255,255,1)');
    g.addColorStop(0.16, 'rgba(255,255,255,0.92)');
    g.addColorStop(0.34, 'rgba(255,255,255,0.42)');
    g.addColorStop(0.62, 'rgba(255,255,255,0.1)');
    g.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, size, size);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.flipY = false;
  tex.needsUpdate = true;
  glossTexture = tex;
  return tex;
}

const envCache = new Map<string, THREE.CanvasTexture>();

/**
 * Procedural studio environment (equirectangular) so PBR metals/glass pick up
 * colorful softbox reflections without shipping an HDR asset. Cached per theme.
 */
export function studioEnvTexture(colors: {
  accent: RGB;
  info: RGB;
  purple: RGB;
  base: RGB;
  light?: boolean;
}): THREE.CanvasTexture {
  const key = `${colors.light ? 'l' : 'd'}:${colors.accent.join(',')}:${colors.info.join(',')}:${colors.purple.join(',')}:${colors.base.join(',')}`;
  const cached = envCache.get(key);
  if (cached) return cached;

  const w = 1024;
  const h = 512;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    if (colors.light) {
      const baseGrad = ctx.createLinearGradient(0, 0, 0, h);
      baseGrad.addColorStop(0, '#f7faff');
      baseGrad.addColorStop(0.5, '#e3ecfb');
      baseGrad.addColorStop(1, '#c9d8f2');
      ctx.fillStyle = baseGrad;
    } else {
      const baseGrad = ctx.createLinearGradient(0, 0, 0, h);
      baseGrad.addColorStop(0, '#0b1428');
      baseGrad.addColorStop(0.48, '#050913');
      baseGrad.addColorStop(1, '#02040a');
      ctx.fillStyle = baseGrad;
    }
    ctx.fillRect(0, 0, w, h);

    const blob = (x: number, y: number, r: number, color: string, alpha: number) => {
      const g = ctx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, color.replace('A', String(alpha)));
      g.addColorStop(0.55, color.replace('A', String(alpha * 0.45)));
      g.addColorStop(1, color.replace('A', '0'));
      ctx.fillStyle = g;
      ctx.fillRect(x - r, y - r, r * 2, r * 2);
    };
    const tint = (c: RGB) => `rgba(${c[0]},${c[1]},${c[2]},A)`;
    const boost = colors.light ? 0.85 : 0.95;
    blob(190, 150, 240, tint(colors.accent), boost);
    blob(760, 170, 210, tint(colors.info), boost * 0.8);
    blob(520, 330, 260, tint(colors.purple), boost * 0.85);
    blob(650, 70, 120, 'rgba(255,255,255,A)', colors.light ? 0.9 : 0.98);
    blob(110, 95, 85, 'rgba(255,255,255,A)', colors.light ? 0.85 : 0.9);
    blob(900, 300, 130, tint(colors.accent), boost * 0.6);
    blob(360, 450, 150, tint(colors.info), boost * 0.55);
    // A horizon light strip / softbox reflection for crisp glossy highlights.
    const strip = ctx.createLinearGradient(0, 220, 0, 250);
    strip.addColorStop(0, 'rgba(255,255,255,0)');
    strip.addColorStop(0.5, `rgba(255,255,255,${colors.light ? 0.55 : 0.75})`);
    strip.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = strip;
    ctx.fillRect(0, 218, w, 34);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.mapping = THREE.EquirectangularReflectionMapping;
  tex.colorSpace = THREE.SRGBColorSpace;
  // Radially symmetric studio gradient; skip GL flip so no flipY state leaks
  // into three's internal empty-texture uploads (avoids driver warnings).
  tex.flipY = false;
  tex.needsUpdate = true;
  envCache.set(key, tex);
  return tex;
}

let flareTex: THREE.CanvasTexture | null = null;

/** Four-point star flare for bright emissive cores. */
export function flareTexture(): THREE.CanvasTexture {
  if (flareTex) return flareTex;
  const size = 256;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    const c = size / 2;
    const g = ctx.createRadialGradient(c, c, 0, c, c, c);
    g.addColorStop(0, 'rgba(255,255,255,0.95)');
    g.addColorStop(0.12, 'rgba(255,255,255,0.5)');
    g.addColorStop(0.4, 'rgba(255,255,255,0.08)');
    g.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, size, size);
    const drawSpike = (horizontal: boolean) => {
      const grad = horizontal ? ctx.createLinearGradient(0, c, size, c) : ctx.createLinearGradient(c, 0, c, size);
      grad.addColorStop(0, 'rgba(255,255,255,0)');
      grad.addColorStop(0.5, 'rgba(255,255,255,0.75)');
      grad.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = grad;
      if (horizontal) {
        ctx.beginPath();
        ctx.moveTo(0, c);
        ctx.lineTo(c, c - 3.5);
        ctx.lineTo(size, c);
        ctx.lineTo(c, c + 3.5);
        ctx.closePath();
      } else {
        ctx.beginPath();
        ctx.moveTo(c, 0);
        ctx.lineTo(c + 3.5, c);
        ctx.lineTo(c, size);
        ctx.lineTo(c - 3.5, c);
        ctx.closePath();
      }
      ctx.fill();
    };
    drawSpike(true);
    drawSpike(false);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.flipY = false;
  tex.needsUpdate = true;
  flareTex = tex;
  return tex;
}

export function createRenderer(canvas: HTMLCanvasElement, opts?: { alpha?: boolean; antialias?: boolean }): THREE.WebGLRenderer {
  const renderer = new THREE.WebGLRenderer({
    canvas,
    alpha: opts?.alpha ?? true,
    antialias: opts?.antialias ?? true,
    powerPreference: 'high-performance',
    premultipliedAlpha: true,
  });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.12;
  return renderer;
}

export function addGlowSprite(
  parent: THREE.Object3D,
  color: THREE.ColorRepresentation,
  scale: number,
  opacity: number
): THREE.Sprite {
  const material = new THREE.SpriteMaterial({
    map: glowTexture(),
    color,
    transparent: true,
    opacity,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    depthTest: true,
  });
  const sprite = new THREE.Sprite(material);
  sprite.scale.setScalar(scale);
  parent.add(sprite);
  return sprite;
}

/** Dispose all geometries / materials / textures in a subtree (does not dispose the renderer). */
export function disposeTree(root: THREE.Object3D): void {
  root.traverse((obj) => {
    const anyObj = obj as unknown as {
      geometry?: THREE.BufferGeometry;
      material?: THREE.Material | THREE.Material[];
    };
    if (anyObj.geometry) anyObj.geometry.dispose();
    const mat = anyObj.material;
    if (Array.isArray(mat)) mat.forEach((m) => m.dispose());
    else if (mat) mat.dispose();
  });
}

export function damp(current: number, goal: number, lambda: number, dt: number): number {
  return current + (goal - current) * (1 - Math.exp(-lambda * dt));
}

export function dampVec(current: THREE.Vector3, goal: THREE.Vector3, lambda: number, dt: number): void {
  const k = 1 - Math.exp(-lambda * dt);
  current.x += (goal.x - current.x) * k;
  current.y += (goal.y - current.y) * k;
  current.z += (goal.z - current.z) * k;
}

/** Draw a rounded rectangle path on a 2D canvas. */
export function roundRectPath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
): void {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  ctx.arcTo(x, y + h, x, y, radius);
  ctx.arcTo(x, y, x + w, y, radius);
  ctx.closePath();
}

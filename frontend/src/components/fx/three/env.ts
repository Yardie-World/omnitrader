import { useEffect, useState, type RefObject } from 'react';

/**
 * Lightweight environment helpers shared by the WebGL scenes and their
 * lazy-loaded wrappers. This module deliberately does NOT import three.js so
 * that pages can probe WebGL support / theme without pulling the 3D engine
 * into the main bundle.
 */

export type RGB = [number, number, number];

export interface ThemePalette {
  accent: RGB;
  accentDim: RGB;
  danger: RGB;
  warning: RGB;
  info: RGB;
  purple: RGB;
  hold: RGB;
  border: RGB;
  base: RGB;
  surface: RGB;
  elevated: RGB;
  gray50: RGB;
  gray200: RGB;
  gray400: RGB;
  gray500: RGB;
  light: boolean;
}

export function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

export function parseRgb(raw: string, fallback: RGB): RGB {
  const parts = raw
    .trim()
    .split(/[\s,]+/)
    .map(Number)
    .filter((n) => Number.isFinite(n));
  if (parts.length >= 3) return [parts[0], parts[1], parts[2]];
  return fallback;
}

/** Parse CSS hex / rgb()/rgba() colors into an [r,g,b] triple. */
export function parseCssColor(raw: string, fallback: RGB): RGB {
  const value = (raw || '').trim();
  if (!value) return fallback;
  if (value.startsWith('#')) {
    const hex = value.slice(1);
    if (hex.length === 3) {
      const r = parseInt(hex[0] + hex[0], 16);
      const g = parseInt(hex[1] + hex[1], 16);
      const b = parseInt(hex[2] + hex[2], 16);
      if ([r, g, b].every(Number.isFinite)) return [r, g, b];
    }
    if (hex.length >= 6) {
      const r = parseInt(hex.slice(0, 2), 16);
      const g = parseInt(hex.slice(2, 4), 16);
      const b = parseInt(hex.slice(4, 6), 16);
      if ([r, g, b].every(Number.isFinite)) return [r, g, b];
    }
    return fallback;
  }
  if (value.startsWith('rgb')) {
    const parts = value
      .replace(/rgba?\(|\)/g, '')
      .split(/[\s,/]+/)
      .map(Number)
      .filter((n) => Number.isFinite(n));
    if (parts.length >= 3) return [parts[0], parts[1], parts[2]];
  }
  return fallback;
}

export function readThemePalette(element?: HTMLElement | null): ThemePalette {
  const styles = getComputedStyle(element ?? document.documentElement);
  const read = (name: string, fallback: RGB) => parseRgb(styles.getPropertyValue(name), fallback);
  const light = document.documentElement.getAttribute('data-theme') === 'light';
  return {
    accent: read('--color-accent', [0, 229, 170]),
    accentDim: read('--color-accent-dim', [0, 184, 148]),
    danger: read('--color-danger', [255, 77, 109]),
    warning: read('--color-warning', [255, 190, 70]),
    info: read('--color-info', [56, 189, 248]),
    purple: read('--color-purple', [167, 139, 250]),
    hold: read('--gray-400', [124, 141, 180]),
    border: read('--color-border', [36, 51, 82]),
    base: read('--color-base', [4, 7, 15]),
    surface: read('--color-surface', [10, 16, 30]),
    elevated: read('--color-elevated', [18, 28, 48]),
    gray50: read('--gray-50', [241, 245, 255]),
    gray200: read('--gray-200', [196, 208, 235]),
    gray400: read('--gray-400', [124, 141, 180]),
    gray500: read('--gray-500', [94, 110, 148]),
    light,
  };
}

/** True when the browser can create a WebGL context (probe only, no engine). */
export function supportsWebGL(): boolean {
  if (typeof window === 'undefined' || typeof document === 'undefined') return false;
  try {
    const canvas = document.createElement('canvas');
    const gl =
      (canvas.getContext('webgl2') as WebGL2RenderingContext | null) ||
      (canvas.getContext('webgl') as WebGLRenderingContext | null) ||
      (canvas.getContext('experimental-webgl') as WebGLRenderingContext | null);
    if (!gl) return false;
    const lose = (gl as WebGLRenderingContext).getExtension('WEBGL_lose_context');
    lose?.loseContext?.();
    return true;
  } catch {
    return false;
  }
}

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || !window.matchMedia) return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/** Reactive ``prefers-reduced-motion`` flag. */
export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(() => prefersReducedMotion());
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const onChange = () => setReduced(mq.matches);
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);
  return reduced;
}

/** Increments whenever the document theme attributes change. */
export function useThemeVersion(): number {
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (typeof window === 'undefined' || typeof MutationObserver === 'undefined') return;
    const mo = new MutationObserver(() => setVersion((v) => v + 1));
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class', 'style'] });
    return () => mo.disconnect();
  }, []);
  return version;
}

/** Tracks whether an element is currently intersecting the viewport. */
export function useInView(ref: RefObject<HTMLElement | null>, rootMargin = '120px'): boolean {
  const [inView, setInView] = useState(true);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === 'undefined') return;
    const io = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry) setInView(entry.isIntersecting);
      },
      { rootMargin }
    );
    io.observe(el);
    return () => io.disconnect();
  }, [ref, rootMargin]);
  return inView;
}

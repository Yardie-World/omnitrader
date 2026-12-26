import {
  ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import type {
  CommunityAction,
  CommunityAgentVote,
  CommunityDelegateResult,
  CommunityGuildSummary,
  CommunityRosterAgent,
} from '../../types/community';
import { supportsWebGL } from '../../components/fx/three/env';

/**
 * HiveCanvas - the live "whole community reasoning" visualization.
 *
 * Layout: 10 guild clusters of quant-lens agents orbit a central consensus
 * core; live LLM delegates sit on an inner orbit between the core and the
 * guilds (they are the only members making real provider calls).  When a run
 * is active the hive animates waves through all agents and streams signal
 * particles into the core.  Everything is drawn on one canvas and respects
 * ``prefers-reduced-motion`` (single static frame, no particles/orbits).
 */

type RGB = [number, number, number];

interface Palette {
  accent: RGB;
  danger: RGB;
  warning: RGB;
  info: RGB;
  purple: RGB;
  hold: RGB;
  border: RGB;
  light: boolean;
}

interface LayoutNode {
  x: number;
  y: number;
  guildIndex: number;
  idx: number;
  id: string;
  guild: string;
}

interface LayoutGuild {
  x: number;
  y: number;
  angle: number;
}

interface Layout {
  w: number;
  h: number;
  cx: number;
  cy: number;
  coreR: number;
  clusterR: number;
  clusterMaxR: number;
  delegateR: number;
  guilds: LayoutGuild[];
  nodes: LayoutNode[];
  nodeById: Map<string, LayoutNode>;
}

interface Particle {
  sx: number;
  sy: number;
  tx: number;
  ty: number;
  t0: number;
  dur: number;
  color: RGB;
  size: number;
}

interface DelegatePos {
  x: number;
  y: number;
  delegate: CommunityDelegateResult;
}

interface TooltipState {
  key: string;
  x: number;
  y: number;
  title: string;
  sub: string;
  body: string;
  meta: string;
  tone: 'buy' | 'sell' | 'hold' | 'info' | 'error' | 'warning';
}

export interface HiveCanvasProps {
  roster: CommunityRosterAgent[];
  guilds: CommunityGuildSummary[];
  agents: CommunityAgentVote[];
  delegates: CommunityDelegateResult[];
  phase: string;
  status: string;
  finalAction?: CommunityAction | null;
  confidence?: number | null;
  progress: number;
  selectedAgentId?: string | null;
  onSelectAgent?: (agentId: string) => void;
  children?: ReactNode;
}

const TWO_PI = Math.PI * 2;

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function parseRgb(raw: string, fallback: RGB): RGB {
  const parts = raw.trim().split(/[\s,]+/).map(Number).filter((n) => Number.isFinite(n));
  if (parts.length >= 3) return [parts[0], parts[1], parts[2]];
  return fallback;
}

function readPalette(el: HTMLElement): Palette {
  const styles = getComputedStyle(el);
  const read = (name: string, fallback: RGB) => parseRgb(styles.getPropertyValue(name), fallback);
  const light = document.documentElement.getAttribute('data-theme') === 'light';
  return {
    accent: read('--color-accent', [0, 229, 170]),
    danger: read('--color-danger', [255, 77, 109]),
    warning: read('--color-warning', [255, 190, 70]),
    info: read('--color-info', [56, 189, 248]),
    purple: read('--color-purple', [167, 139, 250]),
    hold: read('--gray-400', [124, 141, 180]),
    border: read('--color-border', [36, 51, 82]),
    light,
  };
}

function rgba(c: RGB, a: number): string {
  return `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${clamp(a, 0, 1).toFixed(3)})`;
}

function computeLayout(
  w: number,
  h: number,
  guilds: CommunityGuildSummary[],
  roster: CommunityRosterAgent[]
): Layout {
  const cx = w / 2;
  const cy = h / 2;
  const m = Math.min(w, h);
  const coreR = clamp(m * 0.14, 46, 84);
  const count = Math.max(1, guilds.length);
  const clusterR = Math.max(coreR + 40, Math.min(w * 0.345, h * 0.335));
  const clusterMaxR = Math.max(18, Math.min(clusterR - coreR - 26, m * 0.125));
  const innerEdge = Math.max(coreR + 14, clusterR - clusterMaxR - 6);
  const delegateR = (coreR + innerEdge) / 2;

  const byGuild = new Map<string, CommunityRosterAgent[]>();
  for (const agent of roster) {
    const list = byGuild.get(agent.guild);
    if (list) list.push(agent);
    else byGuild.set(agent.guild, [agent]);
  }
  const maxGuildCount = Math.max(1, ...Array.from(byGuild.values()).map((l) => l.length));

  const layoutGuilds: LayoutGuild[] = [];
  const nodes: LayoutNode[] = [];
  guilds.forEach((guild, gi) => {
    const angle = -Math.PI / 2 + (gi / count) * TWO_PI;
    const gx = cx + Math.cos(angle) * clusterR;
    const gy = cy + Math.sin(angle) * clusterR;
    layoutGuilds.push({ x: gx, y: gy, angle });
    const members = byGuild.get(guild.id) || [];
    const groupR = clusterMaxR * Math.sqrt(members.length / maxGuildCount);
    members.forEach((member, idx) => {
      const rr = groupR * Math.sqrt((idx + 0.55) / Math.max(1, members.length));
      const theta = idx * 2.39996323 + gi * 0.9;
      nodes.push({
        x: gx + Math.cos(theta) * rr,
        y: gy + Math.sin(theta) * rr,
        guildIndex: gi,
        idx,
        id: member.id,
        guild: member.guild,
      });
    });
  });

  const nodeById = new Map<string, LayoutNode>();
  for (const node of nodes) nodeById.set(node.id, node);

  return { w, h, cx, cy, coreR, clusterR, clusterMaxR, delegateR, guilds: layoutGuilds, nodes, nodeById };
}

function guildTint(p: Palette, index: number): RGB {
  const cycle: RGB[] = [p.accent, p.info, p.purple, p.accent, p.info, p.warning, p.purple, p.info, p.warning, p.accent];
  return cycle[index % cycle.length];
}

function providerShort(d: CommunityDelegateResult): string {
  const raw = (d.provider || d.label || 'LLM').split(/[^a-zA-Z0-9]/)[0] || 'LLM';
  return raw.slice(0, 7).toUpperCase();
}

/**
 * Crisp canvas-2D hive used as the no-WebGL fallback for HiveScene3D. It also
 * provides the reduced-motion snapshot if the 3D chunk/context is unavailable.
 */
function HiveCanvas2D({
  roster,
  guilds,
  agents,
  delegates,
  phase,
  status,
  finalAction,
  confidence,
  progress,
  selectedAgentId,
  onSelectAgent,
  children,
}: HiveCanvasProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const dprRef = useRef(1);
  const [dims, setDims] = useState({ w: 0, h: 0 });
  const [palette, setPalette] = useState<Palette | null>(null);
  const [reducedMotion, setReducedMotion] = useState<boolean>(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return false;
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  });
  const [tooltip, setTooltip] = useState<TooltipState | null>(null);

  const paletteRef = useRef<Palette | null>(null);
  paletteRef.current = palette;
  const layout = useMemo(
    () => (dims.w > 0 && dims.h > 0 ? computeLayout(dims.w, dims.h, guilds, roster) : null),
    [dims, guilds, roster]
  );
  const layoutRef = useRef<Layout | null>(null);
  layoutRef.current = layout;

  const votes = useMemo(() => {
    const map = new Map<string, CommunityAgentVote>();
    for (const agent of agents) map.set(agent.id, agent);
    return map;
  }, [agents]);
  const votesRef = useRef(votes);
  votesRef.current = votes;
  const hoverRef = useRef<{ type: 'agent' | 'delegate'; id: string } | null>(null);
  const particlesRef = useRef<Particle[]>([]);
  const lastSpawnRef = useRef(0);
  const delegatePosRef = useRef<DelegatePos[]>([]);
  const delegatePosByIdRef = useRef<Map<string, DelegatePos>>(new Map());
  const drawRef = useRef<(now: number) => void>(() => {});

  // ---- sizing + palette (theme aware) ---------------------------------- //
  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas) return;

    const applySize = () => {
      const rect = wrap.getBoundingClientRect();
      const w = Math.max(220, Math.round(rect.width));
      const h = Math.max(240, Math.round(rect.height));
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      dprRef.current = dpr;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      setDims((prev) => (prev.w === w && prev.h === h ? prev : { w, h }));
    };
    applySize();
    const refreshTheme = () => setPalette(readPalette(wrap));
    refreshTheme();

    const ro = new ResizeObserver(() => applySize());
    ro.observe(wrap);
    const mo = new MutationObserver(() => refreshTheme());
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class'] });
    const mq = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    const onMotion = (e: MediaQueryListEvent) => setReducedMotion(e.matches);
    mq?.addEventListener?.('change', onMotion);
    return () => {
      ro.disconnect();
      mo.disconnect();
      mq?.removeEventListener?.('change', onMotion);
    };
  }, []);

  // Keep the CSS core overlay aligned with the canvas core radius.
  const coreDiameter = layout ? Math.round(layout.coreR * 2) : 140;

  // ---- the frame renderer (reads latest render scope on every call) ---- //
  drawRef.current = (now: number) => {
    const canvas = canvasRef.current;
    const lay = layout;
    const p = palette;
    if (!canvas || !lay || !p) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const { w: W, h: H, cx, cy, coreR, clusterR, clusterMaxR, delegateR } = lay;
    const dpr = dprRef.current;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    const scale = clamp(Math.min(W, H) / 560, 0.72, 1.18);
    const t = now / 1000;
    const animate = !reducedMotion;
    const running = status === 'running' || status === 'queued';
    const completed = status === 'completed';
    const failed = status === 'failed';
    const synth = phase === 'synthesis' && running;
    const voteMap = votesRef.current;
    const hasVotes = voteMap.size > 0;

    const voteRgb = (action?: string | null): RGB => (action === 'BUY' ? p.accent : action === 'SELL' ? p.danger : p.hold);
    const coreRgb: RGB = failed
      ? p.danger
      : completed && finalAction
        ? finalAction === 'HOLD'
          ? p.info
          : voteRgb(finalAction)
        : synth
          ? p.purple
          : phase === 'llm' && running
            ? p.info
            : p.accent;
    const coreGlow = failed ? 0.05 : running || completed ? 0.12 + 0.03 * Math.sin(t * 2.2) : 0.07;

    // 1) ambient glow ---------------------------------------------------- //
    const bg = ctx.createRadialGradient(cx, cy, coreR * 0.4, cx, cy, clusterR + clusterMaxR + 34);
    bg.addColorStop(0, rgba(coreRgb, coreGlow));
    bg.addColorStop(0.55, rgba(p.info, p.light ? 0.03 : 0.045));
    bg.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, W, H);

    // 2) orbit rings ----------------------------------------------------- //
    ctx.save();
    ctx.lineWidth = 1;
    ctx.strokeStyle = rgba(p.hold, 0.15);
    ctx.setLineDash([3, 8]);
    ctx.lineDashOffset = animate ? -t * 6 : 0;
    ctx.beginPath();
    ctx.arc(cx, cy, clusterR, 0, TWO_PI);
    ctx.stroke();
    ctx.strokeStyle = rgba(p.info, 0.18);
    ctx.setLineDash([2, 6]);
    ctx.lineDashOffset = animate ? t * 9 : 0;
    ctx.beginPath();
    ctx.arc(cx, cy, delegateR, 0, TWO_PI);
    ctx.stroke();
    ctx.restore();

    // 3) guild -> core energy links ------------------------------------- //
    lay.guilds.forEach((g, gi) => {
      const dx = cx - g.x;
      const dy = cy - g.y;
      const dist = Math.hypot(dx, dy) || 1;
      const ex = cx - (dx / dist) * (coreR + 8);
      const ey = cy - (dy / dist) * (coreR + 8);
      ctx.strokeStyle = rgba(p.hold, 0.13);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(g.x, g.y);
      ctx.lineTo(ex, ey);
      ctx.stroke();
      if (running && animate) {
        ctx.save();
        ctx.strokeStyle = rgba(coreRgb, phase === 'llm' ? 0.2 : 0.42);
        ctx.lineWidth = 1.4;
        ctx.setLineDash([3, 25]);
        ctx.lineDashOffset = -t * (phase === 'llm' ? 26 : 54) - gi * 19;
        ctx.beginPath();
        ctx.moveTo(g.x, g.y);
        ctx.lineTo(ex, ey);
        ctx.stroke();
        ctx.restore();
      }
    });

    // 4) core frame ring + spinning arcs --------------------------------- //
    ctx.strokeStyle = rgba(coreRgb, 0.55);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(cx, cy, coreR, 0, TWO_PI);
    ctx.stroke();

    if (animate && (running || synth)) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(t * (synth ? 1.15 : 0.65));
      const arcs = synth ? 4 : 3;
      for (let k = 0; k < arcs; k += 1) {
        const a0 = (k / arcs) * TWO_PI;
        ctx.beginPath();
        ctx.arc(0, 0, coreR + 6, a0, a0 + TWO_PI / arcs - 0.55);
        ctx.strokeStyle = rgba(k % 2 === 0 ? coreRgb : p.info, synth ? 0.75 : 0.5);
        ctx.lineWidth = synth ? 2.6 : 1.8;
        ctx.lineCap = 'round';
        ctx.stroke();
      }
      ctx.restore();
    }

    // 5) quant-lens agents (all roster nodes) ---------------------------- //
    if (animate) {
      ctx.save();
      for (const node of lay.nodes) {
        const vote = voteMap.get(node.id);
        const gi = node.guildIndex;
        const tint = guildTint(p, gi);
        const wave = 0.5 + 0.5 * Math.sin(t * 2.6 - gi * 0.7 + node.idx * 0.55);
        let color: RGB = p.hold;
        let alpha = 0.45;
        let radius = 1.55 * scale;
        let glow = 0;
        if (vote) {
          color = voteRgb(vote.action);
          if (vote.action === 'HOLD') {
            alpha = 0.52 * (running ? 0.8 + 0.2 * wave : 1);
            radius = (1.5 + vote.confidence * 1.15) * scale;
            if (running) radius *= 0.9 + 0.2 * wave;
          } else {
            alpha = 0.92 * (running ? 0.78 + 0.22 * wave : 1);
            radius = (2.0 + vote.confidence * 2.35) * scale;
            if (running) radius *= 0.9 + 0.24 * wave;
            glow = 1;
          }
        } else if (running) {
          color = tint;
          alpha = 0.3 + 0.52 * wave;
          radius = (1.35 + 1.25 * wave) * scale;
        }
        if (glow) {
          ctx.fillStyle = rgba(color, alpha * 0.16);
          ctx.beginPath();
          ctx.arc(node.x, node.y, radius * 2.7, 0, TWO_PI);
          ctx.fill();
        }
        ctx.fillStyle = rgba(color, alpha);
        ctx.beginPath();
        ctx.arc(node.x, node.y, radius, 0, TWO_PI);
        ctx.fill();

        const selected = selectedAgentId === node.id;
        const hovered = hoverRef.current?.type === 'agent' && hoverRef.current.id === node.id;
        if (selected || hovered) {
          ctx.strokeStyle = rgba(p.accent, selected ? 0.95 : 0.7);
          ctx.lineWidth = selected ? 1.8 : 1.2;
          ctx.beginPath();
          ctx.arc(node.x, node.y, radius + 4.5, 0, TWO_PI);
          ctx.stroke();
        }
      }
      ctx.restore();
    } else {
      // Reduced motion: one calm, readable snapshot.
      for (const node of lay.nodes) {
        const vote = voteMap.get(node.id);
        const color = vote ? voteRgb(vote.action) : p.hold;
        const strong = vote && vote.action !== 'HOLD';
        const radius = vote ? (strong ? (2.0 + vote.confidence * 2.2) * scale : 1.8 * scale) : 1.6 * scale;
        ctx.fillStyle = rgba(color, vote ? (strong ? 0.92 : 0.55) : 0.45);
        ctx.beginPath();
        ctx.arc(node.x, node.y, radius, 0, TWO_PI);
        ctx.fill();
        if (selectedAgentId === node.id) {
          ctx.strokeStyle = rgba(p.accent, 0.9);
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          ctx.arc(node.x, node.y, radius + 4, 0, TWO_PI);
          ctx.stroke();
        }
      }
    }

    // 6) guild short labels (wide canvases only) ------------------------- //
    if (W >= 560 && H >= 360) {
      ctx.save();
      ctx.font = `600 ${Math.round(9.5 * clamp(scale, 0.85, 1))}px 'JetBrains Mono', monospace`;
      ctx.textBaseline = 'middle';
      guilds.forEach((guild, gi) => {
        const g = lay.guilds[gi];
        if (!g) return;
        const cos = Math.cos(g.angle);
        const rLabel = clusterR + clusterMaxR + 12;
        const lx = cx + cos * rLabel;
        const ly = cy + Math.sin(g.angle) * rLabel;
        const active = running && phase === 'quant' && hasVotes;
        ctx.textAlign = cos > 0.35 ? 'left' : cos < -0.35 ? 'right' : 'center';
        ctx.fillStyle = rgba(active ? p.accent : p.hold, active ? 0.9 : 0.75);
        ctx.fillText(`${guild.short} · ${guild.count}`, lx, ly);
      });
      ctx.restore();
    }

    // 7) live LLM delegates on the inner orbit --------------------------- //
    const dl = delegates.length;
    const delegatePositions: DelegatePos[] = [];
    const delegateMap = new Map<string, DelegatePos>();
    if (dl > 0) {
      const orbit = animate ? t * 0.11 : 0;
      for (let i = 0; i < dl; i += 1) {
        const d = delegates[i];
        const ang = -Math.PI / 2 + (i / dl) * TWO_PI + orbit;
        const bx = cx + Math.cos(ang) * delegateR;
        const by = cy + Math.sin(ang) * delegateR;
        delegatePositions.push({ x: bx, y: by, delegate: d });
        delegateMap.set(d.key, { x: bx, y: by, delegate: d });

        const ok = d.status === 'ok';
        const err = d.status === 'error';
        const queued = d.status === 'queued' || d.status === 'configured';
        const pulse = 0.5 + 0.5 * Math.sin(t * 4.2 + i * 1.3);
        let color: RGB = p.info;
        let alpha = 0.65;
        if (err) {
          color = p.danger;
          alpha = 0.55;
        } else if (ok) {
          color = d.action === 'BUY' ? p.accent : d.action === 'SELL' ? p.danger : p.hold;
          alpha = 1;
        } else if (queued) {
          color = running ? p.warning : p.info;
          alpha = running ? 0.7 + 0.3 * pulse : 0.65;
        }
        const baseR = 4.8 * scale;
        const rad = baseR * (queued && running && animate ? 0.78 + 0.26 * pulse : 1);

        // outer halo
        ctx.fillStyle = rgba(color, 0.16);
        ctx.beginPath();
        ctx.arc(bx, by, baseR * 2.4, 0, TWO_PI);
        ctx.fill();
        // ring
        ctx.strokeStyle = rgba(color, 0.7);
        ctx.lineWidth = 1.3;
        ctx.beginPath();
        ctx.arc(bx, by, baseR + 3.2, 0, TWO_PI);
        ctx.stroke();
        if (queued && running && animate) {
          const ex = baseR + 5 + pulse * 7;
          ctx.strokeStyle = rgba(color, 0.35 * (1 - pulse));
          ctx.beginPath();
          ctx.arc(bx, by, ex, 0, TWO_PI);
          ctx.stroke();
        }
        // body
        ctx.fillStyle = rgba(color, alpha);
        ctx.beginPath();
        ctx.arc(bx, by, rad, 0, TWO_PI);
        ctx.fill();
        // free-route marker: tiny inner dot ring
        if (d.is_free) {
          ctx.strokeStyle = rgba(p.light ? [255, 255, 255] : [8, 12, 24], 0.85);
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.arc(bx, by, Math.max(1.4, rad * 0.42), 0, TWO_PI);
          ctx.stroke();
        }
        // hover / status glyph
        if (hoverRef.current?.type === 'delegate' && hoverRef.current.id === d.key) {
          ctx.strokeStyle = rgba(p.accent, 0.95);
          ctx.lineWidth = 1.8;
          ctx.beginPath();
          ctx.arc(bx, by, baseR + 6.5, 0, TWO_PI);
          ctx.stroke();
        }
        if (err) {
          ctx.strokeStyle = rgba(p.danger, 0.9);
          ctx.lineWidth = 1.3;
          const c = baseR * 0.5;
          ctx.beginPath();
          ctx.moveTo(bx - c, by - c);
          ctx.lineTo(bx + c, by + c);
          ctx.moveTo(bx + c, by - c);
          ctx.lineTo(bx - c, by + c);
          ctx.stroke();
        } else if (ok && d.action === 'HOLD') {
          ctx.strokeStyle = rgba(p.light ? [255, 255, 255] : [8, 12, 24], 0.9);
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          ctx.moveTo(bx - baseR * 0.42, by);
          ctx.lineTo(bx + baseR * 0.42, by);
          ctx.stroke();
        }
        // provider label when there is room
        if (delegateR >= 76) {
          ctx.font = `600 ${Math.max(8, Math.round(8.6 * scale))}px 'JetBrains Mono', monospace`;
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.fillStyle = rgba(p.light ? p.hold : p.hold, ok || err || running ? 0.92 : 0.7);
          ctx.fillText(providerShort(d), bx, by + baseR + 13.5);
        }
      }
    }
    delegatePosRef.current = delegatePositions;
    delegatePosByIdRef.current = delegateMap;

    // 8) consensus ripple / completed halo ------------------------------- //
    if (animate && running && phase === 'consensus') {
      const q = (t * 0.85) % 1;
      const rr = coreR + 8 + q * (clusterR - coreR + clusterMaxR * 0.65);
      ctx.strokeStyle = rgba(coreRgb, (1 - q) * 0.4);
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, rr, 0, TWO_PI);
      ctx.stroke();
    } else if (animate && completed) {
      const breathe = 0.5 + 0.5 * Math.sin(t * 1.4);
      ctx.strokeStyle = rgba(coreRgb, 0.2 + 0.14 * breathe);
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR + 11 + breathe * 3, 0, TWO_PI);
      ctx.stroke();
    }

    // 9) signal particles: agents/delegates streaming into the core ------ //
    const particles = particlesRef.current;
    if (animate) {
      let rate = 0;
      let mode: 'node' | 'delegate' | 'none' = 'none';
      if (running) {
        if (phase === 'quant' || phase === 'brief' || phase === 'queued') {
          rate = 40;
          mode = 'node';
        } else if (phase === 'llm') {
          rate = hasVotes ? 22 : 30;
          mode = hasVotes && delegatePositions.length ? 'delegate' : 'node';
        } else if (phase === 'synthesis') {
          rate = 28;
          mode = delegatePositions.length ? 'delegate' : 'node';
        } else if (phase === 'consensus') {
          rate = 18;
          mode = 'node';
        }
      } else if (completed && lay.nodes.length > 0) {
        rate = 2.2;
        mode = 'node';
      }

      const minGap = rate > 0 ? 1000 / rate : Number.POSITIVE_INFINITY;
      if (rate > 0 && now - lastSpawnRef.current > minGap && particles.length < 84) {
        lastSpawnRef.current = now;
        if (mode === 'delegate' && delegatePositions.length > 0) {
          const okOnes = delegatePositions.filter((dp) => dp.delegate.status === 'ok');
          const pickPool = okOnes.length > 0 && (phase === 'synthesis' || Math.random() < 0.7) ? okOnes : delegatePositions;
          const chosen = pickPool[Math.floor(Math.random() * pickPool.length)];
          const d = chosen.delegate;
          const color: RGB =
            d.status === 'error'
              ? p.danger
              : d.status === 'ok'
                ? d.action === 'BUY'
                  ? p.accent
                  : d.action === 'SELL'
                    ? p.danger
                    : p.info
                : p.warning;
          const dx = cx - chosen.x;
          const dy = cy - chosen.y;
          const dist = Math.hypot(dx, dy) || 1;
          particles.push({
            sx: chosen.x,
            sy: chosen.y,
            tx: cx - (dx / dist) * (coreR + 3),
            ty: cy - (dy / dist) * (coreR + 3),
            t0: now,
            dur: 460 + Math.random() * 250,
            color,
            size: 2.6 * scale,
          });
        } else if (mode === 'node' && lay.nodes.length > 0) {
          const node = lay.nodes[Math.floor(Math.random() * lay.nodes.length)];
          const vote = voteMap.get(node.id);
          const color = vote ? voteRgb(vote.action) : guildTint(p, node.guildIndex);
          const dx = cx - node.x;
          const dy = cy - node.y;
          const dist = Math.hypot(dx, dy) || 1;
          const ambient = completed && !running;
          particles.push({
            sx: node.x,
            sy: node.y,
            tx: cx - (dx / dist) * (coreR + 3),
            ty: cy - (dy / dist) * (coreR + 3),
            t0: now,
            dur: ambient ? 1700 + Math.random() * 600 : 620 + Math.random() * 460,
            color,
            size: (ambient ? 1.7 : 2.1) * scale,
          });
        }
      }
    }

    if (animate) {
      for (let i = particles.length - 1; i >= 0; i -= 1) {
        const pt = particles[i];
        const raw = (now - pt.t0) / pt.dur;
        if (raw >= 1) {
          particles.splice(i, 1);
          continue;
        }
        const e = raw * raw * (3 - 2 * raw);
        const x = pt.sx + (pt.tx - pt.sx) * e;
        const y = pt.sy + (pt.ty - pt.sy) * e;
        const tx2 = x - (pt.tx - pt.sx) * 0.085;
        const ty2 = y - (pt.ty - pt.sy) * 0.085;
        ctx.strokeStyle = rgba(pt.color, 0.45 * (1 - raw));
        ctx.lineWidth = Math.max(1, pt.size * 0.85);
        ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.moveTo(tx2, ty2);
        ctx.lineTo(x, y);
        ctx.stroke();
        ctx.fillStyle = rgba(pt.color, 0.9 * (1 - raw * 0.55));
        ctx.beginPath();
        ctx.arc(x, y, pt.size * (0.65 + 0.5 * (1 - raw)), 0, TWO_PI);
        ctx.fill();
      }
    }

    // 10) rotating reasoning sweep while a run is active ----------------- //
    if (animate && running) {
      const outer = clusterR + clusterMaxR + 6;
      const sweep = t * (phase === 'llm' ? 0.42 : 0.8);
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(sweep);
      const grad = ctx.createLinearGradient(0, 0, outer, 0);
      grad.addColorStop(0, rgba(coreRgb, 0));
      grad.addColorStop(0.55, rgba(coreRgb, 0.05));
      grad.addColorStop(1, rgba(coreRgb, 0.0));
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.arc(0, 0, outer, -0.17, 0.17);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }
  };

  // ---- animation loop (disabled under reduced motion) ------------------ //
  useEffect(() => {
    if (reducedMotion || !palette || dims.w === 0 || dims.h === 0) return;
    let raf = 0;
    const loop = (now: number) => {
      drawRef.current(now);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [reducedMotion, palette, dims.w, dims.h]);

  // Redraw immediately on every render; this is also the sole draw path for
  // reduced-motion users (one static frame per state update).
  useEffect(() => {
    if (reducedMotion && palette) drawRef.current(performance.now());
  });

  // ---- pointer hover tooltip + click-to-explore ------------------------ //
  const hitTest = useCallback((mx: number, my: number): { tooltip: TooltipState; agentId?: string } | null => {
    const lay = layoutRef.current;
    const p = paletteRef.current;
    if (!lay || !p) return null;
    for (const dp of delegatePosRef.current) {
      const dist = Math.hypot(dp.x - mx, dp.y - my);
      if (dist <= 17) {
        const d = dp.delegate;
        const tone: TooltipState['tone'] =
          d.status === 'error'
            ? 'error'
            : d.status === 'ok'
              ? d.action === 'BUY'
                ? 'buy'
                : d.action === 'SELL'
                  ? 'sell'
                  : 'hold'
              : d.status === 'queued' || d.status === 'configured'
                ? 'warning'
                : 'info';
        const state =
          d.status === 'ok'
            ? `${d.action} · ${Math.round((d.confidence || 0) * 100)}% confidence`
            : d.status === 'error'
              ? 'Delegate call failed'
              : d.status === 'queued'
                ? 'Queued — waiting for response'
                : d.status;
        return {
          tooltip: {
            key: `delegate:${d.key}`,
            x: mx,
            y: my,
            title: `${d.label || d.provider}`,
            sub: `${d.is_free ? 'FREE route · ' : ''}${d.source === 'saved' ? 'saved provider' : 'server-configured LLM'}${d.latency_ms != null ? ` · ${d.latency_ms} ms` : ''}`,
            body: d.rationale || d.error || state,
            meta: state,
            tone,
          },
        };
      }
    }
    const votesMap = votesRef.current;
    let best: LayoutNode | null = null;
    let bestDist = 11 * 11;
    for (const node of lay.nodes) {
      const dx = node.x - mx;
      const dy = node.y - my;
      const dd = dx * dx + dy * dy;
      if (dd < bestDist) {
        bestDist = dd;
        best = node;
      }
    }
    if (!best) return null;
    const vote = votesMap.get(best.id);
    const tone: TooltipState['tone'] = !vote
      ? 'info'
      : vote.action === 'BUY'
        ? 'buy'
        : vote.action === 'SELL'
          ? 'sell'
          : 'hold';
    return {
      agentId: best.id,
      tooltip: {
        key: `agent:${best.id}`,
        x: mx,
        y: my,
        title: vote ? `${vote.name}` : best.id,
        sub: vote ? `${vote.guild_name} · ${vote.role}` : best.guild,
        body: vote ? vote.rationale : 'Quant-lens persona waiting for the next community run.',
        meta: vote ? `${vote.action} · ${Math.round(vote.confidence * 100)}% model confidence · score ${vote.score.toFixed(2)}` : '',
        tone,
      },
    };
  }, []);

  const handlePointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const wrap = wrapRef.current;
    if (!wrap) return;
    const rect = wrap.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const hit = hitTest(mx, my);
    const nextHover = hit
      ? hit.agentId
        ? { type: 'agent' as const, id: hit.agentId }
        : { type: 'delegate' as const, id: hit.tooltip.key.replace(/^delegate:/, '') }
      : null;
    hoverRef.current = nextHover;
    const maxW = rect.width;
    const maxH = rect.height;
    if (!hit) {
      setTooltip((prev) => (prev ? null : prev));
      return;
    }
    const tipW = 260;
    const tipH = 128;
    const tx = clamp(mx + 16, 8, Math.max(8, maxW - tipW - 8));
    const ty = clamp(my + 16, 8, Math.max(8, maxH - tipH - 8));
    const padded = { ...hit.tooltip, x: tx, y: ty };
    setTooltip((prev) =>
      prev && prev.key === padded.key && Math.abs(prev.x - tx) < 4 && Math.abs(prev.y - ty) < 4 ? prev : padded
    );
  };

  const handlePointerLeave = () => {
    hoverRef.current = null;
    setTooltip(null);
  };

  const handleClick = () => {
    const cur = tooltip;
    if (!cur) return;
    if (cur.key.startsWith('agent:') && onSelectAgent) {
      onSelectAgent(cur.key.slice('agent:'.length));
    }
  };

  // ---- accessible summary of what is on screen ------------------------- //
  const summary = useMemo(() => {
    const counts = { BUY: 0, SELL: 0, HOLD: 0 };
    for (const v of agents) counts[v.action] += 1;
    const okDelegates = delegates.filter((d) => d.status === 'ok').length;
    const base = `Hive visualization: ${roster.length || guilds.reduce((n, g) => n + g.count, 0)} quant-lens agents in ${guilds.length} guilds and ${delegates.length} live LLM delegates. Status ${status}, phase ${phase}, ${progress}% complete.`;
    if (status === 'completed' && finalAction) {
      return `${base} Consensus ${finalAction} with ${Math.round((confidence ?? 0) * 100)}% model confidence. ${counts.BUY} buy, ${counts.SELL} sell, ${counts.HOLD} hold. ${okDelegates} delegate(s) responded.`;
    }
    if (status === 'running') {
      return `${base} ${counts.BUY} buy, ${counts.SELL} sell, ${counts.HOLD} hold recorded so far; ${okDelegates} delegate(s) responded.`;
    }
    return base;
  }, [agents, confidence, delegates, finalAction, guilds, phase, progress, roster.length, status]);

  return (
    <div
      ref={wrapRef}
      role="img"
      aria-label={summary}
      className="relative h-[420px] w-full touch-pan-y select-none overflow-hidden rounded-2xl sm:h-[480px] xl:h-[560px]"
      style={{ ['--hive-core' as string]: `${coreDiameter}px` }}
      onPointerMove={handlePointerMove}
      onPointerLeave={handlePointerLeave}
      onClick={handleClick}
      data-testid="community-hive"
    >
      <canvas ref={canvasRef} aria-hidden="true" className="absolute inset-0 block h-full w-full" />
      {/* Central core rendered in HTML for crisp, theme-aware typography */}
      <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
        <div
          className="hive-core flex flex-col items-center justify-center rounded-full text-center"
          style={{ width: 'var(--hive-core, 140px)', height: 'var(--hive-core, 140px)' }}
        >
          {children}
        </div>
      </div>
      {tooltip && (
        <div
          className="pointer-events-none absolute z-20 w-[260px] rounded-xl border border-border/80 bg-surface/95 p-2.5 text-left shadow-2xl backdrop-blur-xl"
          style={{ left: tooltip.x, top: tooltip.y }}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="truncate font-display text-xs font-semibold text-gray-100">{tooltip.title}</span>
            <span
              className={`h-2 w-2 flex-shrink-0 rounded-full ${
                tooltip.tone === 'buy'
                  ? 'bg-accent shadow-[0_0_8px_rgb(var(--color-accent)/0.9)]'
                  : tooltip.tone === 'sell'
                    ? 'bg-danger shadow-[0_0_8px_rgb(var(--color-danger)/0.9)]'
                    : tooltip.tone === 'error'
                      ? 'bg-danger'
                      : tooltip.tone === 'warning'
                        ? 'bg-warning'
                        : 'bg-info'
              }`}
              aria-hidden="true"
            />
          </div>
          <div className="mt-0.5 truncate font-mono text-[9px] uppercase tracking-wider text-gray-500">{tooltip.sub}</div>
          {tooltip.body && <div className="mt-1.5 line-clamp-4 text-[11px] leading-snug text-gray-300">{tooltip.body}</div>}
          {tooltip.meta && <div className="mt-1.5 font-mono text-[9px] text-gray-400">{tooltip.meta}</div>}
        </div>
      )}
    </div>
  );
}

type HiveScene3DComponent = ComponentType<HiveCanvasProps & { onSceneError?: () => void }>;

/**
 * HiveCanvas — lazy-loads the photorealistic WebGL Hive (three.js) and falls
 * back to the canvas-2D hive when WebGL is unavailable or the 3D chunk fails.
 */
export default function HiveCanvas(props: HiveCanvasProps) {
  const [Scene, setScene] = useState<HiveScene3DComponent | null>(null);
  const [failed, setFailed] = useState(false);
  const [webgl] = useState<boolean>(() => supportsWebGL());

  useEffect(() => {
    let alive = true;
    if (!webgl) return;
    import('./HiveScene3D')
      .then((mod) => {
        if (alive) setScene(() => mod.default);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [webgl]);

  if (Scene && !failed) {
    return <Scene {...props} onSceneError={() => setFailed(true)} />;
  }
  return <HiveCanvas2D {...props} />;
}

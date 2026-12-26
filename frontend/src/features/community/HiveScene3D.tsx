import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import * as THREE from 'three';
import {
  Crosshair,
  Eye,
  EyeOff,
  Maximize2,
  Minimize2,
  Pause,
  Play,
  RotateCcw,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import type {
  CommunityAgentVote,
  CommunityDelegateResult,
  CommunityRosterAgent,
} from '../../types/community';
import {
  clamp,
  readThemePalette,
  supportsWebGL,
  useReducedMotion,
  useThemeVersion,
  type RGB,
  type ThemePalette,
} from '../../components/fx/three/env';
import {
  addGlowSprite,
  createRenderer,
  damp,
  dampVec,
  disposeTree,
  flareTexture,
  glowTexture,
  roundRectPath,
  studioEnvTexture,
  toColor,
} from '../../components/fx/three/core';
import type { HiveCanvasProps } from './HiveCanvas';

/**
 * HiveScene3D — photorealistic WebGL "whole community reasoning" observatory.
 *
 * 400 quant-lens agents live in 10 three-dimensional guild clusters around a
 * glazed plasma core; live LLM delegates orbit on an inner ring with Saturn
 * rings + additive bloom. Active runs stream signal particles into the core.
 *
 * Interactions: drag to orbit, wheel / buttons to zoom, double-click reset,
 * camera presets, auto-rotate toggle, label toggle, focus-selected, fullscreen,
 * hover tooltips and click-to-inspect. Auto animation pauses off-screen / in
 * background tabs; prefers-reduced-motion renders a single static frame and
 * disables auto-rotation + particles (manual orbit still works).
 */

type HoverTarget = { kind: 'agent' | 'delegate'; key: string; id: string } | null;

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

interface NodeInfo {
  id: string;
  guild: string;
  guildIndex: number;
  idx: number;
  pos: THREE.Vector3;
  baseRadius: number;
  tint: THREE.Color;
}

interface GuildCenter {
  id: string;
  short: string;
  count: number;
  index: number;
  center: THREE.Vector3;
  label: THREE.Vector3;
}

interface DelegateEntry {
  key: string;
  group: THREE.Group;
  bodyMat: THREE.MeshPhysicalMaterial;
  ringMat: THREE.MeshStandardMaterial;
  ring2Mat: THREE.MeshStandardMaterial;
  glow: THREE.Sprite;
  baseAngle: number;
  radius: number;
  baseY: number;
}

interface Particle {
  slot: number;
  start: THREE.Vector3;
  mid: THREE.Vector3;
  end: THREE.Vector3;
  color: THREE.Color;
  t0: number;
  dur: number;
}

interface CameraGoal {
  az: number;
  pol: number;
  dist: number;
  look: THREE.Vector3;
}

interface HiveSceneApi {
  zoomBy: (factor: number) => void;
  reset: () => void;
  focusSelected: () => void;
  setView: (index: number) => void;
  orbitBy: (dx: number, dy: number) => void;
}

const TWO_PI = Math.PI * 2;
const FOV = 42;
const VIEW_PRESETS = [
  { name: 'Perspective', short: 'PER', az: 0.32, pol: 1.06, distK: 0.99 },
  { name: 'Top', short: 'TOP', az: 0.0, pol: 0.38, distK: 1.26 },
  { name: 'Low', short: 'LOW', az: 0.62, pol: 1.33, distK: 0.96 },
] as const;
const DEFAULT_ZOOM = VIEW_PRESETS[0].distK;

function rgbaStr(c: RGB, a: number): string {
  return `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${clamp(a, 0, 1).toFixed(3)})`;
}

function providerShort(d: CommunityDelegateResult): string {
  const raw = (d.provider || d.label || 'LLM').split(/[^a-zA-Z0-9]/)[0] || 'LLM';
  return raw.slice(0, 7).toUpperCase();
}

function guildTint(p: ThemePalette, index: number): RGB {
  const cycle: RGB[] = [p.accent, p.info, p.purple, p.accent, p.info, p.warning, p.purple, p.info, p.warning, p.accent];
  return cycle[index % cycle.length];
}

function actionRgb(p: ThemePalette, action?: string | null): RGB {
  return action === 'BUY' ? p.accent : action === 'SELL' ? p.danger : p.hold;
}

function ToolbarButton({
  label,
  onClick,
  children,
  pressed,
  disabled,
}: {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
  pressed?: boolean;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
      className={`inline-flex h-6 w-6 items-center justify-center rounded-md transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-30 ${
        pressed ? 'bg-accent/15 text-accent' : 'text-gray-400 hover:bg-accent/15 hover:text-accent'
      }`}
    >
      {children}
    </button>
  );
}

export default function HiveScene3D(props: HiveCanvasProps & { onSceneError?: () => void }) {
  const {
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
    onSceneError,
  } = props;

  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const overlayRef = useRef<HTMLCanvasElement>(null);
  const tooltipRef = useRef<TooltipState | null>(null);

  const [tooltip, setTooltip] = useState<TooltipState | null>(null);
  tooltipRef.current = tooltip;
  const [autoRotate, setAutoRotate] = useState(true);
  const [showLabels, setShowLabels] = useState(true);
  const [fullscreen, setFullscreen] = useState(false);
  const [viewIndex, setViewIndex] = useState(0);
  const [ready, setReady] = useState(false);

  const reducedMotion = useReducedMotion();
  const reducedRef = useRef(reducedMotion);
  reducedRef.current = reducedMotion;
  const themeVersion = useThemeVersion();

  const autoRotateRef = useRef(autoRotate);
  autoRotateRef.current = autoRotate;
  const showLabelsRef = useRef(showLabels);
  showLabelsRef.current = showLabels;
  const dataRef = useRef({ phase, status, finalAction, confidence, progress, selectedAgentId, agents, delegates });
  dataRef.current = { phase, status, finalAction, confidence, progress, selectedAgentId, agents, delegates };
  const onSelectRef = useRef(onSelectAgent);
  onSelectRef.current = onSelectAgent;
  const rosterRef = useRef(roster);
  rosterRef.current = roster;
  const guildsRef = useRef(guilds);
  guildsRef.current = guilds;

  const votes = useMemo(() => {
    const map = new Map<string, CommunityAgentVote>();
    for (const agent of agents) map.set(agent.id, agent);
    return map;
  }, [agents]);
  const votesRef = useRef(votes);
  votesRef.current = votes;

  const rosterMap = useMemo(() => {
    const map = new Map<string, CommunityRosterAgent>();
    for (const member of roster) map.set(member.id, member);
    return map;
  }, [roster]);
  const rosterMapRef = useRef(rosterMap);
  rosterMapRef.current = rosterMap;

  const hoverRef = useRef<HoverTarget>(null);
  const dragRef = useRef<{ pointerId: number; lastX: number; lastY: number; moved: boolean; pointerType: string } | null>(null);
  const dirtyRef = useRef(true);
  const apiRef = useRef<HiveSceneApi | null>(null);
  const hitTestRef = useRef<((mx: number, my: number) => { target: TooltipState; hover: HoverTarget } | null) | null>(null);
  const sizeRef = useRef({ w: 0, h: 0 });
  const errorRef = useRef(onSceneError);
  errorRef.current = onSceneError;

  const worldKey = useMemo(() => {
    const g = guilds.map((item) => `${item.id}:${item.count}`).join('|');
    return `${g}#${roster.length}#${roster[0]?.id ?? ''}#${roster[roster.length - 1]?.id ?? ''}`;
  }, [guilds, roster]);

  // ---- build / rebuild the WebGL world on theme or roster change -------- //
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
      renderer.toneMappingExposure = 1.14;
    } catch {
      errorRef.current?.();
      return;
    }

    const palette = readThemePalette();
    const light = palette.light;
    const activeGuilds = guildsRef.current;
    const activeRoster = rosterRef.current;

    const scene = new THREE.Scene();
    scene.environment = studioEnvTexture({
      accent: palette.accent,
      info: palette.info,
      purple: palette.purple,
      base: palette.base,
      light,
    });
    scene.environmentIntensity = light ? 0.62 : 0.9;

    const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 140);
    const world = new THREE.Group();
    scene.add(world);

    // ---- palette colors ------------------------------------------------
    const accentCol = toColor(palette.accent);
    const dangerCol = toColor(palette.danger);
    const infoCol = toColor(palette.info);
    const purpleCol = toColor(palette.purple);
    const holdCol = toColor(palette.hold);
    const warningCol = toColor(palette.warning);

    const voteColor = (action?: string | null): THREE.Color =>
      action === 'BUY' ? accentCol : action === 'SELL' ? dangerCol : holdCol;

    // ---- lighting ------------------------------------------------------
    scene.add(new THREE.AmbientLight(0xffffff, light ? 0.55 : 0.34));
    const keyLight = new THREE.DirectionalLight(0xffffff, light ? 1.7 : 2.5);
    keyLight.position.set(7, 11, 9);
    scene.add(keyLight);
    const fillLight = new THREE.DirectionalLight(toColor(palette.info), light ? 0.5 : 0.8);
    fillLight.position.set(-8, 5, -6);
    scene.add(fillLight);

    const coreColor = accentCol.clone();
    const coreTargetColor = accentCol.clone();
    const coreLight = new THREE.PointLight(accentCol.clone(), light ? 18 : 55, 34, 2);
    scene.add(coreLight);

    // ---- far nebula blooms + dust --------------------------------------
    const nebulaDefs: { pos: [number, number, number]; rgb: RGB; scale: number }[] = [
      { pos: [-7, 2.5, -9], rgb: palette.accent, scale: 17 },
      { pos: [8, 1.5, -10], rgb: palette.purple, scale: 15 },
      { pos: [0, -4, -11], rgb: palette.info, scale: 18 },
    ];
    for (const neb of nebulaDefs) {
      const bloom = addGlowSprite(world, toColor(neb.rgb), neb.scale, light ? 0.05 : 0.13);
      bloom.position.set(neb.pos[0], neb.pos[1], neb.pos[2]);
    }

    const dustCount = 360;
    const dustPos = new Float32Array(dustCount * 3);
    const dustCol = new Float32Array(dustCount * 3);
    const dustTints = [accentCol, infoCol, purpleCol, toColor(palette.gray50)];
    for (let i = 0; i < dustCount; i += 1) {
      const r = 12 + Math.random() * 14;
      const theta = Math.random() * TWO_PI;
      const phi = Math.acos(2 * Math.random() - 1);
      dustPos[i * 3] = r * Math.sin(phi) * Math.cos(theta);
      dustPos[i * 3 + 1] = (Math.random() - 0.5) * 16;
      dustPos[i * 3 + 2] = r * Math.sin(phi) * Math.sin(theta) * 0.8 - 2;
      const c = dustTints[i % dustTints.length].clone().multiplyScalar(0.3 + Math.random() * 0.55);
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
        size: 0.17,
        sizeAttenuation: true,
        vertexColors: true,
        transparent: true,
        opacity: light ? 0.45 : 0.7,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      })
    );
    world.add(dust);

    // ---- orbit rails ---------------------------------------------------
    const railMatHold = new THREE.MeshBasicMaterial({
      color: holdCol,
      transparent: true,
      opacity: light ? 0.22 : 0.28,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
    const railMatInfo = new THREE.MeshBasicMaterial({
      color: infoCol,
      transparent: true,
      opacity: light ? 0.28 : 0.4,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
    const railMatAccent = new THREE.MeshBasicMaterial({
      color: accentCol,
      transparent: true,
      opacity: light ? 0.14 : 0.2,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
      side: THREE.DoubleSide,
    });
    const addRail = (inner: number, outer: number, mat: THREE.Material) => {
      const rail = new THREE.Mesh(new THREE.RingGeometry(inner, outer, 160), mat);
      rail.rotation.x = -Math.PI / 2;
      world.add(rail);
      return rail;
    };
    addRail(6.33, 6.38, railMatHold);
    addRail(7.7, 7.73, railMatAccent);
    addRail(3.68, 3.75, railMatInfo);
    addRail(2.05, 2.07, railMatAccent);

    // ---- quant-lens guild clusters -------------------------------------
    const GUILD_RING = 6.35;
    const byGuild = new Map<string, CommunityRosterAgent[]>();
    for (const member of activeRoster) {
      const list = byGuild.get(member.guild);
      if (list) list.push(member);
      else byGuild.set(member.guild, [member]);
    }
    const maxGuildCount = Math.max(1, ...Array.from(byGuild.values()).map((list) => list.length));
    const guildCount = Math.max(1, activeGuilds.length);
    const nodeInfos: NodeInfo[] = [];
    const guildCenters: GuildCenter[] = [];
    const nodeIndexById = new Map<string, number>();

    activeGuilds.forEach((guild, gi) => {
      const angle = -Math.PI / 2 + (gi / guildCount) * TWO_PI;
      const gx = Math.cos(angle) * GUILD_RING;
      const gz = Math.sin(angle) * GUILD_RING;
      const gy = Math.sin(gi * 1.9) * 0.4;
      guildCenters.push({
        id: guild.id,
        short: guild.short,
        count: guild.count,
        index: gi,
        center: new THREE.Vector3(gx, gy, gz),
        label: new THREE.Vector3(gx * 1.22, gy + 1.55, gz * 1.22),
      });
      const members = byGuild.get(guild.id) || [];
      const groupR = 1.18 * Math.sqrt(members.length / maxGuildCount);
      const tintRgb = guildTint(palette, gi);
      const tintCol = toColor(tintRgb, 0.9);
      members.forEach((member, idx) => {
        const r = groupR * Math.sqrt((idx + 0.55) / Math.max(1, members.length));
        const theta = idx * 2.39996323 + gi * 0.9;
        const pos = new THREE.Vector3(
          gx + Math.cos(theta) * r,
          gy + Math.sin(theta * 2.3 + idx * 0.31) * 0.48,
          gz + Math.sin(theta) * r * 0.95
        );
        const index = nodeInfos.length;
        nodeIndexById.set(member.id, index);
        nodeInfos.push({
          id: member.id,
          guild: member.guild,
          guildIndex: gi,
          idx,
          pos,
          baseRadius: 0.088 * (0.82 + 0.18 * Math.sqrt(members.length / maxGuildCount)),
          tint: tintCol,
        });
      });
    });

    // Node bodies (instanced glossy beads)
    const nodeGeo = new THREE.SphereGeometry(1, 10, 8);
    const nodeMat = new THREE.MeshPhysicalMaterial({
      color: 0xffffff,
      roughness: 0.2,
      metalness: 0.25,
      clearcoat: 1,
      clearcoatRoughness: 0.15,
      envMapIntensity: 1.5,
    });
    const nodesMesh = new THREE.InstancedMesh(nodeGeo, nodeMat, Math.max(1, nodeInfos.length));
    nodesMesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    nodesMesh.frustumCulled = false;
    world.add(nodesMesh);

    // Node halo points (additive glow)
    const haloPos = new Float32Array(Math.max(1, nodeInfos.length) * 3);
    const haloCol = new Float32Array(Math.max(1, nodeInfos.length) * 3);
    nodeInfos.forEach((node, i) => {
      haloPos[i * 3] = node.pos.x;
      haloPos[i * 3 + 1] = node.pos.y;
      haloPos[i * 3 + 2] = node.pos.z;
    });
    const haloGeo = new THREE.BufferGeometry();
    haloGeo.setAttribute('position', new THREE.BufferAttribute(haloPos, 3));
    haloGeo.setAttribute('color', new THREE.BufferAttribute(haloCol, 3));
    const haloMat = new THREE.PointsMaterial({
      map: glowTexture(),
      size: 0.82,
      sizeAttenuation: true,
      vertexColors: true,
      transparent: true,
      opacity: light ? 0.62 : 0.88,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const halo = new THREE.Points(haloGeo, haloMat);
    halo.frustumCulled = false;
    world.add(halo);

    // ---- consensus core -------------------------------------------------
    const coreGroup = new THREE.Group();
    world.add(coreGroup);

    const coreSphereMat = new THREE.MeshPhysicalMaterial({
      color: accentCol.clone().multiplyScalar(light ? 0.42 : 0.24),
      emissive: accentCol.clone().multiplyScalar(light ? 0.16 : 0.26),
      emissiveIntensity: light ? 0.55 : 0.9,
      metalness: 0.86,
      roughness: 0.08,
      clearcoat: 1,
      clearcoatRoughness: 0.05,
      iridescence: 0.9,
      iridescenceIOR: 1.5,
      iridescenceThicknessRange: [120, 440],
      envMapIntensity: light ? 1.2 : 1.7,
      transparent: true,
      opacity: 0.9,
    });
    const coreSphere = new THREE.Mesh(new THREE.SphereGeometry(1.3, 40, 28), coreSphereMat);
    coreGroup.add(coreSphere);

    const plasmaMat = new THREE.MeshStandardMaterial({
      color: accentCol.clone().lerp(new THREE.Color(0xffffff), 0.2),
      emissive: accentCol.clone(),
      emissiveIntensity: 2.4,
      metalness: 0.35,
      roughness: 0.28,
      flatShading: true,
    });
    const plasma = new THREE.Mesh(new THREE.IcosahedronGeometry(0.82, 1), plasmaMat);
    coreGroup.add(plasma);

    const coreWireMat = new THREE.MeshBasicMaterial({
      color: infoCol,
      wireframe: true,
      transparent: true,
      opacity: light ? 0.22 : 0.16,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const coreWire = new THREE.Mesh(new THREE.IcosahedronGeometry(1.42, 1), coreWireMat);
    coreGroup.add(coreWire);

    const coreHalo = addGlowSprite(coreGroup, accentCol.clone(), 8.2, light ? 0.22 : 0.46);
    const coreFlare = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: flareTexture(),
        color: accentCol.clone().lerp(new THREE.Color(0xffffff), 0.28),
        transparent: true,
        opacity: light ? 0.32 : 0.62,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      })
    );
    coreFlare.scale.setScalar(9.5);
    coreGroup.add(coreFlare);

    const coreRingMatA = new THREE.MeshStandardMaterial({
      color: accentCol.clone().multiplyScalar(0.45),
      emissive: accentCol.clone(),
      emissiveIntensity: light ? 0.8 : 1.25,
      metalness: 1,
      roughness: 0.18,
      envMapIntensity: 1.5,
    });
    const coreRingMatB = new THREE.MeshStandardMaterial({
      color: infoCol.clone().multiplyScalar(0.45),
      emissive: infoCol.clone(),
      emissiveIntensity: light ? 0.75 : 1.15,
      metalness: 1,
      roughness: 0.2,
      envMapIntensity: 1.5,
    });
    const coreRingMatC = new THREE.MeshStandardMaterial({
      color: purpleCol.clone().multiplyScalar(0.45),
      emissive: purpleCol.clone(),
      emissiveIntensity: light ? 0.75 : 1.15,
      metalness: 1,
      roughness: 0.2,
      envMapIntensity: 1.5,
    });
    const ringA = new THREE.Group();
    ringA.add(new THREE.Mesh(new THREE.TorusGeometry(1.86, 0.02, 8, 140), coreRingMatA));
    const arcA = new THREE.Mesh(
      new THREE.TorusGeometry(1.86, 0.05, 8, 48, Math.PI * 0.4),
      new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: accentCol, emissiveIntensity: 2.0, metalness: 0.4, roughness: 0.2 })
    );
    ringA.add(arcA);
    ringA.rotation.set(1.05, 0, 0.2);
    coreGroup.add(ringA);

    const ringB = new THREE.Group();
    ringB.add(new THREE.Mesh(new THREE.TorusGeometry(2.2, 0.016, 8, 140), coreRingMatB));
    ringB.rotation.set(-0.55, 0.2, 0.3);
    coreGroup.add(ringB);

    const ringC = new THREE.Group();
    ringC.add(new THREE.Mesh(new THREE.TorusGeometry(2.58, 0.014, 8, 140), coreRingMatC));
    ringC.rotation.set(0.4, 0.9, -0.3);
    coreGroup.add(ringC);

    // consensus / completion ripples
    const rippleMats = [0, 1].map(
      () =>
        new THREE.MeshBasicMaterial({
          color: accentCol.clone(),
          transparent: true,
          opacity: 0,
          blending: THREE.AdditiveBlending,
          depthWrite: false,
          side: THREE.DoubleSide,
        })
    );
    const ripples = rippleMats.map((mat) => {
      const mesh = new THREE.Mesh(new THREE.RingGeometry(0.955, 1.0, 120), mat);
      mesh.rotation.x = -Math.PI / 2;
      mesh.position.y = 0.03;
      mesh.visible = false;
      world.add(mesh);
      return mesh;
    });

    // ---- delegates (rebuilt when delegate keys change) -----------------
    const delegateGroup = new THREE.Group();
    world.add(delegateGroup);
    const delegateEntries: DelegateEntry[] = [];
    let delegateSig = '';
    const delegateBodyGeo = new THREE.SphereGeometry(1, 32, 24);
    const delegateRingGeo = new THREE.TorusGeometry(1, 0.075, 8, 56);
    const delegateRing2Geo = new THREE.TorusGeometry(1, 0.045, 8, 48);

    const clearDelegates = () => {
      for (const entry of delegateEntries) {
        delegateGroup.remove(entry.group);
        entry.group.traverse((obj) => {
          const m = obj as unknown as { geometry?: THREE.BufferGeometry; material?: THREE.Material | THREE.Material[] };
          if (m.geometry && m.geometry !== delegateBodyGeo && m.geometry !== delegateRingGeo && m.geometry !== delegateRing2Geo) {
            m.geometry.dispose();
          }
          if (m.material) {
            if (Array.isArray(m.material)) m.material.forEach((x) => x.dispose());
            else m.material.dispose();
          }
        });
      }
      delegateEntries.length = 0;
    };

    const syncDelegates = (list: CommunityDelegateResult[]) => {
      const sig = list.map((d) => d.key).join('|');
      if (sig === delegateSig) return;
      delegateSig = sig;
      clearDelegates();
      const count = Math.max(1, list.length);
      list.forEach((d, i) => {
        const group = new THREE.Group();
        const bodyMat = new THREE.MeshPhysicalMaterial({
          color: infoCol.clone(),
          emissive: infoCol.clone(),
          emissiveIntensity: 1.0,
          metalness: 0.55,
          roughness: 0.16,
          clearcoat: 1,
          clearcoatRoughness: 0.08,
          envMapIntensity: 1.5,
        });
        const body = new THREE.Mesh(delegateBodyGeo, bodyMat);
        body.scale.setScalar(0.3);
        group.add(body);

        const ringMat = new THREE.MeshStandardMaterial({
          color: 0xffffff,
          emissive: infoCol.clone(),
          emissiveIntensity: 1.4,
          metalness: 1,
          roughness: 0.2,
          envMapIntensity: 1.4,
        });
        const saturn = new THREE.Mesh(delegateRingGeo, ringMat);
        saturn.scale.setScalar(0.52);
        saturn.rotation.set(Math.PI / 2.25, 0.25 + i * 0.5, 0.18);
        group.add(saturn);

        const ring2Mat = new THREE.MeshStandardMaterial({
          color: infoCol.clone(),
          emissive: infoCol.clone(),
          emissiveIntensity: 0.9,
          metalness: 0.8,
          roughness: 0.25,
        });
        const outer = new THREE.Mesh(delegateRing2Geo, ring2Mat);
        outer.scale.setScalar(0.68);
        outer.rotation.set(Math.PI / 2.6, -0.3, 0.4 + i * 0.4);
        outer.visible = Boolean(d.is_free);
        group.add(outer);

        const glow = addGlowSprite(group, infoCol.clone(), 2.1, light ? 0.28 : 0.55);
        delegateGroup.add(group);
        delegateEntries.push({
          key: d.key,
          group,
          bodyMat,
          ringMat,
          ring2Mat,
          glow,
          baseAngle: -Math.PI / 2 + (i / count) * TWO_PI,
          radius: 3.72,
          baseY: Math.sin(i * 1.7) * 0.28,
        });
      });
    };

    // ---- highlight rings ------------------------------------------------
    const highlightGeo = new THREE.TorusGeometry(1, 0.07, 8, 48);
    const hoverRing = new THREE.Mesh(
      highlightGeo,
      new THREE.MeshBasicMaterial({
        color: accentCol.clone(),
        transparent: true,
        opacity: 0.9,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        depthTest: false,
      })
    );
    hoverRing.visible = false;
    hoverRing.renderOrder = 5;
    world.add(hoverRing);

    const selectRing = new THREE.Mesh(
      highlightGeo,
      new THREE.MeshBasicMaterial({
        color: accentCol.clone(),
        transparent: true,
        opacity: 0.95,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
        depthTest: false,
      })
    );
    selectRing.visible = false;
    selectRing.renderOrder = 6;
    world.add(selectRing);

    // ---- signal particles ----------------------------------------------
    const MAX_PARTICLES = 96;
    const pPos = new Float32Array(MAX_PARTICLES * 3);
    const pCol = new Float32Array(MAX_PARTICLES * 3);
    for (let i = 0; i < MAX_PARTICLES; i += 1) pPos[i * 3 + 1] = -999;
    const pGeo = new THREE.BufferGeometry();
    pGeo.setAttribute('position', new THREE.BufferAttribute(pPos, 3));
    pGeo.setAttribute('color', new THREE.BufferAttribute(pCol, 3));
    const pMat = new THREE.PointsMaterial({
      map: glowTexture(),
      size: 0.3,
      sizeAttenuation: true,
      vertexColors: true,
      transparent: true,
      opacity: 0.95,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const particlePoints = new THREE.Points(pGeo, pMat);
    particlePoints.frustumCulled = false;
    world.add(particlePoints);
    const activeParticles: Particle[] = [];
    let nextSlot = 0;
    let spawnAcc = 0;

    // ---- camera state ---------------------------------------------------
    const size = { w: 1, h: 1 };
    let fit = 20;
    const bounds = { min: 10, max: 32 };
    const cam = { az: 0.35, pol: 1.08, dist: fit, look: new THREE.Vector3() };
    const goal: CameraGoal = { az: 0.35, pol: 1.08, dist: fit, look: new THREE.Vector3() };
    let viewCursor = 0;

    const computeFit = (aspect: number): number => {
      const halfTan = Math.tan((FOV * Math.PI) / 360);
      return clamp(21.6 / (2 * halfTan * Math.max(0.45, aspect)), 17.5, 34);
    };

    const applyPreset = (index: number) => {
      const preset = VIEW_PRESETS[index % VIEW_PRESETS.length];
      goal.az = preset.az;
      goal.pol = preset.pol;
      goal.dist = clamp(fit * preset.distK, bounds.min, bounds.max);
      goal.look.set(0, 0, 0);
    };

    const layout = () => {
      const rect = wrap.getBoundingClientRect();
      const w = Math.max(220, Math.round(rect.width));
      const h = Math.max(240, Math.round(rect.height));
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      renderer.setPixelRatio(dpr);
      renderer.setSize(w, h, false);
      overlay.width = Math.round(w * dpr);
      overlay.height = Math.round(h * dpr);
      overlay.style.width = `${w}px`;
      overlay.style.height = `${h}px`;
      size.w = w;
      size.h = h;
      sizeRef.current = { w, h };
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      const oldFit = fit;
      fit = computeFit(w / h);
      bounds.min = fit * 0.46;
      bounds.max = fit * 1.42;
      if (oldFit > 0) {
        const k = fit / oldFit;
        goal.dist = clamp(goal.dist * k, bounds.min, bounds.max);
        cam.dist = clamp(cam.dist * k, bounds.min, bounds.max);
      }
      // If the user has not zoomed away from the default, re-seat the camera.
      if (Math.abs(goal.dist - fit * DEFAULT_ZOOM) < 0.3 || Math.abs(cam.dist - fit * DEFAULT_ZOOM) < 0.3) {
        goal.dist = fit * DEFAULT_ZOOM;
        cam.dist = fit * DEFAULT_ZOOM;
      }
      // Resizing clears the label overlay; force a repaint even when static.
      dirtyRef.current = true;
    };

    layout();
    goal.dist = fit * DEFAULT_ZOOM;
    cam.dist = fit * DEFAULT_ZOOM;
    applyPreset(0);
    cam.az = goal.az;
    cam.pol = goal.pol;
    cam.dist = goal.dist;
    cam.look.copy(goal.look);
    const ro = new ResizeObserver(() => layout());
    ro.observe(wrap);

    // ---- overlay 2D context + projection --------------------------------
    const octx = overlay.getContext('2d');
    const projVec = new THREE.Vector3();
    const project = (p: THREE.Vector3): { x: number; y: number; vis: boolean } => {
      projVec.copy(p).project(camera);
      return {
        x: (projVec.x * 0.5 + 0.5) * size.w,
        y: (-projVec.y * 0.5 + 0.5) * size.h,
        vis: projVec.z > -1 && projVec.z < 1,
      };
    };

    const drawOverlay = () => {
      if (!octx) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      octx.setTransform(dpr, 0, 0, dpr, 0, 0);
      octx.clearRect(0, 0, size.w, size.h);
      const W = size.w;
      const data = dataRef.current;
      const running = data.status === 'running' || data.status === 'queued';
      const hasVotes = votesRef.current.size > 0;
      const selectedGuild = data.selectedAgentId ? nodeIndexById.get(data.selectedAgentId) : undefined;
      const selectedGuildIndex =
        selectedGuild != null ? nodeInfos[selectedGuild]?.guildIndex : undefined;

      // delegate labels + status glyphs
      for (const entry of delegateEntries) {
        const d = data.delegates.find((item) => item.key === entry.key);
        if (!d) continue;
        const sp = project(entry.group.position);
        if (!sp.vis) continue;
        const ok = d.status === 'ok';
        const err = d.status === 'error';
        const colorRgb: RGB = err
          ? palette.danger
          : ok
            ? actionRgb(palette, d.action)
            : d.status === 'queued' || d.status === 'configured'
              ? running
                ? palette.warning
                : palette.info
              : palette.info;
        if (err) {
          octx.strokeStyle = rgbaStr(colorRgb, 0.95);
          octx.lineWidth = 1.6;
          octx.lineCap = 'round';
          const c = 6;
          octx.beginPath();
          octx.moveTo(sp.x - c, sp.y - c);
          octx.lineTo(sp.x + c, sp.y + c);
          octx.moveTo(sp.x + c, sp.y - c);
          octx.lineTo(sp.x - c, sp.y + c);
          octx.stroke();
        } else if (ok && d.action === 'HOLD') {
          octx.strokeStyle = rgbaStr(light ? [255, 255, 255] : [8, 12, 24], 0.95);
          octx.lineWidth = 1.8;
          octx.lineCap = 'round';
          octx.beginPath();
          octx.moveTo(sp.x - 5, sp.y);
          octx.lineTo(sp.x + 5, sp.y);
          octx.stroke();
        }
        if (showLabelsRef.current && W >= 400) {
          octx.font = '600 8.5px "JetBrains Mono", monospace';
          octx.textAlign = 'center';
          octx.textBaseline = 'middle';
          octx.fillStyle = rgbaStr(
            light ? palette.gray500 : palette.gray400,
            ok || err || running || d.status === 'configured' ? 0.95 : 0.65
          );
          octx.fillText(providerShort(d), sp.x, sp.y + 24);
        }
      }

      // guild short labels with glass pills + leader lines
      if (showLabelsRef.current && W >= 540) {
        octx.font = '600 9.5px "JetBrains Mono", monospace';
        octx.textBaseline = 'middle';
        const activeQuant = running && data.phase === 'quant' && hasVotes;
        for (const gc of guildCenters) {
          const lp = project(gc.label);
          const cp = project(gc.center);
          if (!lp.vis) continue;
          const active = activeQuant || selectedGuildIndex === gc.index;
          const text = `${gc.short} · ${gc.count}`;
          const tw = octx.measureText(text).width;
          const padX = 6;
          const pillW = tw + padX * 2;
          const pillH = 17;
          const x = lp.x - pillW / 2;
          const y = lp.y - pillH / 2;
          if (cp.vis) {
            octx.strokeStyle = rgbaStr(active ? palette.accent : palette.hold, active ? 0.4 : 0.2);
            octx.lineWidth = 1;
            octx.beginPath();
            octx.moveTo(cp.x, cp.y);
            octx.lineTo(lp.x, y + pillH);
            octx.stroke();
          }
          roundRectPath(octx, x, y, pillW, pillH, 6);
          octx.fillStyle = light ? 'rgba(250,252,255,0.82)' : 'rgba(4,8,18,0.62)';
          octx.fill();
          octx.strokeStyle = active
            ? rgbaStr(palette.accent, 0.65)
            : light
              ? 'rgba(148,172,210,0.55)'
              : rgbaStr(palette.border, 0.9);
          octx.lineWidth = 1;
          octx.stroke();
          octx.textAlign = 'center';
          octx.fillStyle = rgbaStr(active ? palette.accent : light ? palette.gray200 : palette.gray200, active ? 0.98 : 0.86);
          octx.fillText(text, lp.x, lp.y + 0.5);
        }
      }
    };

    // ---- node sync (votes / selection / hover) --------------------------
    const dummy = new THREE.Object3D();
    const tmpColor = new THREE.Color();
    const nodeRadii = new Float32Array(Math.max(1, nodeInfos.length));
    let lastVotesRef: Map<string, CommunityAgentVote> | null = null;
    let lastSelected: string | null | undefined = undefined;
    let lastHoverKey = '__init__';
    let lastRunningState: boolean | null = null;
    let lastCompletedState: boolean | null = null;

    const syncNodes = (data: typeof dataRef.current) => {
      const running = data.status === 'running' || data.status === 'queued';
      const completed = data.status === 'completed';
      const voteMap = votesRef.current;
      const hover = hoverRef.current;
      const selectedId = data.selectedAgentId ?? null;
      const haloAttr = haloGeo.getAttribute('color') as THREE.BufferAttribute;
      for (let i = 0; i < nodeInfos.length; i += 1) {
        const node = nodeInfos[i];
        const vote = voteMap.get(node.id);
        let color: THREE.Color;
        let radius = node.baseRadius;
        let glowStrength: number;
        if (vote) {
          color = voteColor(vote.action);
          if (vote.action === 'HOLD') {
            radius = node.baseRadius * (1.0 + vote.confidence * 0.42);
            glowStrength = 0.4 + vote.confidence * 0.25;
          } else {
            radius = node.baseRadius * (1.28 + vote.confidence * 1.25);
            glowStrength = 0.7 + vote.confidence * 0.3;
          }
        } else {
          color = node.tint;
          glowStrength = running ? 0.34 : 0.22;
        }
        const isSelected = selectedId === node.id;
        const isHovered = hover?.kind === 'agent' && hover.id === node.id;
        if (isSelected) {
          radius *= 1.95;
          glowStrength = Math.min(1.15, glowStrength + 0.35);
        } else if (isHovered) {
          radius *= 1.55;
          glowStrength = Math.min(1.15, glowStrength + 0.25);
        }
        nodeRadii[i] = radius;
        dummy.position.copy(node.pos);
        dummy.quaternion.identity();
        dummy.scale.setScalar(radius);
        dummy.updateMatrix();
        nodesMesh.setMatrixAt(i, dummy.matrix);
        nodesMesh.setColorAt(i, color);
        tmpColor.copy(color).multiplyScalar(glowStrength);
        haloAttr.setXYZ(i, tmpColor.r, tmpColor.g, tmpColor.b);
      }
      nodesMesh.instanceMatrix.needsUpdate = true;
      if (nodesMesh.instanceColor) nodesMesh.instanceColor.needsUpdate = true;
      haloAttr.needsUpdate = true;
      lastVotesRef = voteMap;
      lastSelected = selectedId;
      lastHoverKey = hover?.key ?? '';
      lastRunningState = running;
      lastCompletedState = completed;
    };

    // ---- hit testing (screen-space projection) --------------------------
    hitTestRef.current = (mx: number, my: number) => {
      const data = dataRef.current;
      const running = data.status === 'running' || data.status === 'queued';
      const voteMap = votesRef.current;
      const W = size.w;
      const H = size.h;
      // delegates first (larger targets)
      for (const entry of delegateEntries) {
        const d = data.delegates.find((item) => item.key === entry.key);
        if (!d) continue;
        const sp = project(entry.group.position);
        if (!sp.vis) continue;
        if (Math.hypot(sp.x - mx, sp.y - my) <= 22) {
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
            hover: { kind: 'delegate', key: `delegate:${d.key}`, id: d.key },
            target: {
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
      // quant-lens agents
      let bestIdx = -1;
      let bestDist = 15 * 15;
      if (W > 0 && H > 0) {
        for (let i = 0; i < nodeInfos.length; i += 1) {
          const sp = project(nodeInfos[i].pos);
          if (!sp.vis) continue;
          const dx = sp.x - mx;
          const dy = sp.y - my;
          const dd = dx * dx + dy * dy;
          if (dd < bestDist) {
            bestDist = dd;
            bestIdx = i;
          }
        }
      }
      if (bestIdx < 0) return null;
      const node = nodeInfos[bestIdx];
      const vote = voteMap.get(node.id);
      const member = rosterMapRef.current.get(node.id);
      const guild = activeGuilds[node.guildIndex];
      const tone: TooltipState['tone'] = !vote
        ? 'info'
        : vote.action === 'BUY'
          ? 'buy'
          : vote.action === 'SELL'
            ? 'sell'
            : 'hold';
      return {
        hover: { kind: 'agent', key: `agent:${node.id}`, id: node.id },
        target: {
          key: `agent:${node.id}`,
          x: mx,
          y: my,
          title: vote ? vote.name : member?.name || node.id,
          sub: vote
            ? `${vote.guild_name} · ${vote.role}`
            : `${guild?.name || member?.guild_name || node.guild}${member?.role ? ` · ${member.role}` : ''}`,
          body: vote ? vote.rationale : 'Quant-lens persona waiting for the next community run.',
          meta: vote
            ? `${vote.action} · ${Math.round(vote.confidence * 100)}% model confidence · score ${vote.score.toFixed(2)}`
            : `No vote recorded${running ? ' yet' : ' in this session'}`,
          tone,
        },
      };
    };

    // ---- camera helpers exposed to the toolbar --------------------------
    apiRef.current = {
      zoomBy: (factor: number) => {
        goal.dist = clamp(goal.dist * factor, bounds.min, bounds.max);
        dirtyRef.current = true;
      },
      reset: () => {
        viewCursor = 0;
        applyPreset(0);
        dirtyRef.current = true;
      },
      focusSelected: () => {
        const id = dataRef.current.selectedAgentId;
        if (!id) return;
        const idx = nodeIndexById.get(id);
        if (idx == null) return;
        goal.look.copy(nodeInfos[idx].pos);
        goal.dist = clamp(fit * 0.5, bounds.min, bounds.max);
        goal.pol = 1.04;
        dirtyRef.current = true;
      },
      setView: (index: number) => {
        viewCursor = ((index % VIEW_PRESETS.length) + VIEW_PRESETS.length) % VIEW_PRESETS.length;
        applyPreset(viewCursor);
        dirtyRef.current = true;
      },
      orbitBy: (dx: number, dy: number) => {
        goal.az -= dx * 0.006;
        goal.pol = clamp(goal.pol - dy * 0.005, 0.28, 1.42);
        dirtyRef.current = true;
      },
    };

    // ---- pointer / wheel interaction ------------------------------------
    const pointerHover = { tx: 0, ty: 0, x: 0, y: 0 };

    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const factor = e.deltaY > 0 ? 1.09 : 0.92;
      goal.dist = clamp(goal.dist * factor, bounds.min, bounds.max);
      dirtyRef.current = true;
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });

    const onDblClick = () => {
      viewCursor = 0;
      applyPreset(0);
      dirtyRef.current = true;
    };
    canvas.addEventListener('dblclick', onDblClick);

    const onContextLost = (event: Event) => {
      event.preventDefault();
      errorRef.current?.();
    };
    canvas.addEventListener('webglcontextlost', onContextLost);

    // ---- visibility / pause ---------------------------------------------
    let visible = true;
    const io = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry) visible = entry.isIntersecting;
      },
      { threshold: 0.01 }
    );
    io.observe(wrap);

    // ---- render loop ----------------------------------------------------
    const clock = new THREE.Clock();
    let raf = 0;
    let first = true;
    const tempVec = new THREE.Vector3();
    const tempCol = new THREE.Color();

    const frame = () => {
      raf = requestAnimationFrame(frame);
      if (!visible || document.hidden) {
        clock.getDelta();
        return;
      }
      const animate = !reducedRef.current;
      if (!animate && !dirtyRef.current) {
        clock.getDelta();
        return;
      }
      const dt = Math.min(0.05, clock.getDelta());
      if (!animate) dirtyRef.current = false;
      const t = animate ? clock.elapsedTime : 0;

      const data = dataRef.current;
      const running = data.status === 'running' || data.status === 'queued';
      const completed = data.status === 'completed';
      const failed = data.status === 'failed';
      const synth = data.phase === 'synthesis' && running;
      const hasVotes = votesRef.current.size > 0;

      // camera
      const drag = dragRef.current;
      if (animate) {
        if (autoRotateRef.current && !drag?.moved) goal.az += dt * 0.055;
        pointerHover.x += (pointerHover.tx - pointerHover.x) * (1 - Math.exp(-dt * 2.1));
        pointerHover.y += (pointerHover.ty - pointerHover.y) * (1 - Math.exp(-dt * 2.1));
        cam.az = damp(cam.az, goal.az, 7, dt);
        cam.pol = damp(cam.pol, goal.pol, 7, dt);
        cam.dist = damp(cam.dist, goal.dist, 6, dt);
        dampVec(cam.look, goal.look, 6, dt);
      } else {
        cam.az = goal.az;
        cam.pol = goal.pol;
        cam.dist = goal.dist;
        cam.look.copy(goal.look);
        pointerHover.x = 0;
        pointerHover.y = 0;
      }
      const sinPol = Math.sin(cam.pol);
      const camOffsetX = cam.dist * sinPol * Math.sin(cam.az) + pointerHover.x * 0.25;
      const camOffsetY = cam.dist * Math.cos(cam.pol) - pointerHover.y * 0.2;
      const camOffsetZ = cam.dist * sinPol * Math.cos(cam.az);
      camera.position.set(cam.look.x + camOffsetX, cam.look.y + camOffsetY, cam.look.z + camOffsetZ);
      camera.lookAt(cam.look);

      // delegate sync + orbit positions
      syncDelegates(data.delegates);
      const orbitAngle = animate ? t * 0.085 : 0;
      for (let i = 0; i < delegateEntries.length; i += 1) {
        const entry = delegateEntries[i];
        const ang = entry.baseAngle + orbitAngle;
        entry.group.position.set(
          Math.cos(ang) * entry.radius,
          entry.baseY + (animate ? Math.sin(t * 0.9 + i * 1.4) * 0.1 : 0),
          Math.sin(ang) * entry.radius
        );
        const d = data.delegates.find((item) => item.key === entry.key);
        if (!d) continue;
        const ok = d.status === 'ok';
        const err = d.status === 'error';
        const queued = d.status === 'queued' || d.status === 'configured';
        const pulse = 0.5 + 0.5 * Math.sin(t * 4.2 + i * 1.3);
        let col = infoCol;
        let glowOpacity = 0.5;
        let emissive = 0.9;
        if (err) {
          col = dangerCol;
          glowOpacity = 0.3;
          emissive = 0.5;
        } else if (ok) {
          col = voteColor(d.action);
          glowOpacity = 0.72;
          emissive = 1.6;
        } else if (queued) {
          col = running ? warningCol : infoCol;
          glowOpacity = animate && running ? 0.35 + 0.45 * pulse : 0.4;
          emissive = 1.0;
        }
        entry.bodyMat.color.copy(col);
        entry.bodyMat.emissive.copy(col);
        entry.bodyMat.emissiveIntensity = emissive;
        entry.ringMat.color.copy(col).multiplyScalar(0.7);
        entry.ringMat.emissive.copy(col);
        entry.ring2Mat.color.copy(col);
        entry.ring2Mat.emissive.copy(col);
        (entry.glow.material as THREE.SpriteMaterial).color.copy(col);
        (entry.glow.material as THREE.SpriteMaterial).opacity = light ? glowOpacity * 0.55 : glowOpacity;
        const s = queued && running && animate ? 0.94 + 0.12 * pulse : 1;
        entry.group.scale.setScalar(s);
        // marker ring visibility reflects free route
        entry.ring2Mat.opacity = d.is_free ? 1 : 0;
      }

      // nodes
      const hover = hoverRef.current;
      const hoverKey = hover?.key ?? '';
      if (
        lastVotesRef !== votesRef.current ||
        lastSelected !== (data.selectedAgentId ?? null) ||
        lastHoverKey !== hoverKey ||
        lastRunningState !== running ||
        lastCompletedState !== completed
      ) {
        syncNodes(data);
      }

      // core colors
      const coreRgb: RGB = failed
        ? palette.danger
        : completed && data.finalAction
          ? data.finalAction === 'HOLD'
            ? palette.info
            : actionRgb(palette, data.finalAction)
          : synth
            ? palette.purple
            : data.phase === 'llm' && running
              ? palette.info
              : palette.accent;
      coreTargetColor.copy(toColor(coreRgb));
      if (animate) coreColor.lerp(coreTargetColor, 1 - Math.exp(-dt * 2.8));
      else coreColor.copy(coreTargetColor);

      plasmaMat.emissive.copy(coreColor);
      plasmaMat.color.copy(coreColor).lerp(new THREE.Color(0xffffff), 0.22);
      coreSphereMat.emissive.copy(coreColor).multiplyScalar(light ? 0.2 : 0.3);
      coreSphereMat.color.copy(coreColor).multiplyScalar(light ? 0.42 : 0.25);
      coreLight.color.copy(coreColor);
      coreLight.intensity = (light ? 18 : 55) * (running || completed ? 1.05 + 0.1 * Math.sin(t * 2.2) : 0.85);
      ripples.forEach((ripple) => {
        (ripple.material as THREE.MeshBasicMaterial).color.copy(coreColor);
      });

      // core + machine animation
      if (animate) {
        plasma.rotation.y = t * (synth ? 0.9 : 0.42);
        plasma.rotation.x = t * 0.24;
        coreWire.rotation.y = -t * 0.28;
        coreWire.rotation.x = t * 0.14;
        plasma.scale.setScalar(1 + 0.06 * Math.sin(t * 2.4));
        ringA.rotation.y = t * (synth ? 0.95 : 0.55);
        ringB.rotation.y = -t * 0.38;
        ringB.rotation.x = -0.55 + Math.sin(t * 0.32) * 0.18;
        ringC.rotation.z = t * 0.3;
        ringC.rotation.x = 0.4 + Math.sin(t * 0.24) * 0.2;
        (coreHalo.material as THREE.SpriteMaterial).color.copy(coreColor);
        (coreHalo.material as THREE.SpriteMaterial).opacity =
          (light ? 0.2 : 0.4) + (running ? 0.08 : 0.04) * Math.sin(t * 2.2);
        (coreFlare.material as THREE.SpriteMaterial).color.copy(coreColor).lerp(new THREE.Color(0xffffff), 0.3);
        (coreFlare.material as THREE.SpriteMaterial).opacity =
          (light ? 0.3 : 0.58) + 0.07 * Math.sin(t * 1.8 + 0.5);
        coreFlare.material.rotation = t * 0.1;
        haloMat.size = 0.8 + (running ? 0.06 * Math.sin(t * 2.6) : 0);
        dust.rotation.y = t * 0.012;
        dust.rotation.x = Math.sin(t * 0.05) * 0.03;
      } else {
        plasma.rotation.set(0.2, 0.5, 0);
        coreWire.rotation.set(0, 0, 0);
        ringA.rotation.set(1.05, 0.4, 0.2);
        ringB.rotation.set(-0.55, 0.7, 0.3);
        ringC.rotation.set(0.4, 0.9, 0.3);
        (coreHalo.material as THREE.SpriteMaterial).color.copy(coreColor);
        (coreHalo.material as THREE.SpriteMaterial).opacity = light ? 0.2 : 0.4;
        (coreFlare.material as THREE.SpriteMaterial).color.copy(coreColor).lerp(new THREE.Color(0xffffff), 0.3);
        (coreFlare.material as THREE.SpriteMaterial).opacity = light ? 0.3 : 0.58;
      }

      // ripples
      if (animate && running && data.phase === 'consensus') {
        for (let k = 0; k < 2; k += 1) {
          const q = (t * 0.5 + k * 0.5) % 1;
          const rr = 2.5 + q * 6.6;
          ripples[k].visible = true;
          ripples[k].scale.setScalar(rr);
          (ripples[k].material as THREE.MeshBasicMaterial).opacity = (1 - q) * 0.42;
        }
      } else if (completed) {
        const breathe = animate ? 0.5 + 0.5 * Math.sin(t * 1.5) : 0.5;
        ripples[0].visible = true;
        ripples[0].scale.setScalar(2.95 + breathe * 0.14);
        (ripples[0].material as THREE.MeshBasicMaterial).opacity = 0.22 + breathe * 0.14;
        ripples[1].visible = false;
      } else {
        ripples[0].visible = false;
        ripples[1].visible = false;
      }

      // highlight rings around hovered / selected nodes
      if (hover?.kind === 'agent') {
        const idx = nodeIndexById.get(hover.id);
        if (idx != null) {
          hoverRing.visible = true;
          hoverRing.position.copy(nodeInfos[idx].pos);
          hoverRing.quaternion.copy(camera.quaternion);
          hoverRing.scale.setScalar(nodeRadii[idx] * 3.1);
          (hoverRing.material as THREE.MeshBasicMaterial).color.copy(accentCol);
          (hoverRing.material as THREE.MeshBasicMaterial).opacity = 0.85;
        } else hoverRing.visible = false;
      } else if (hover?.kind === 'delegate') {
        const entry = delegateEntries.find((item) => item.key === hover.id);
        if (entry) {
          hoverRing.visible = true;
          hoverRing.position.copy(entry.group.position);
          hoverRing.quaternion.copy(camera.quaternion);
          hoverRing.scale.setScalar(0.62);
          (hoverRing.material as THREE.MeshBasicMaterial).color.copy(infoCol);
          (hoverRing.material as THREE.MeshBasicMaterial).opacity = 0.85;
        } else hoverRing.visible = false;
      } else {
        hoverRing.visible = false;
      }

      if (data.selectedAgentId) {
        const idx = nodeIndexById.get(data.selectedAgentId);
        if (idx != null) {
          selectRing.visible = true;
          selectRing.position.copy(nodeInfos[idx].pos);
          selectRing.quaternion.copy(camera.quaternion);
          const pulse = animate ? 1 + 0.07 * Math.sin(t * 3.2) : 1;
          selectRing.scale.setScalar(nodeRadii[idx] * 3.35 * pulse);
          (selectRing.material as THREE.MeshBasicMaterial).opacity = animate ? 0.75 + 0.2 * Math.sin(t * 3.2) : 0.9;
        } else selectRing.visible = false;
      } else {
        selectRing.visible = false;
      }

      // signal particles streaming into the core
      if (animate) {
        let rate = 0;
        let mode: 'node' | 'delegate' | 'none' = 'none';
        if (running) {
          if (data.phase === 'quant' || data.phase === 'brief' || data.phase === 'queued') {
            rate = 38;
            mode = 'node';
          } else if (data.phase === 'llm') {
            rate = hasVotes ? 20 : 28;
            mode = hasVotes && delegateEntries.length ? 'delegate' : 'node';
          } else if (data.phase === 'synthesis') {
            rate = 26;
            mode = delegateEntries.length ? 'delegate' : 'node';
          } else if (data.phase === 'consensus') {
            rate = 16;
            mode = 'node';
          }
        } else if (completed && nodeInfos.length > 0) {
          rate = 2.4;
          mode = 'node';
        }
        spawnAcc += rate * dt;
        let guard = 0;
        while (spawnAcc >= 1 && activeParticles.length < MAX_PARTICLES && guard < 6) {
          spawnAcc -= 1;
          guard += 1;
          if (mode === 'delegate' && delegateEntries.length > 0) {
            const okEntries = delegateEntries.filter((entry) => {
              const d = data.delegates.find((item) => item.key === entry.key);
              return d?.status === 'ok';
            });
            const pool = okEntries.length > 0 && (data.phase === 'synthesis' || Math.random() < 0.7) ? okEntries : delegateEntries;
            const entry = pool[Math.floor(Math.random() * pool.length)];
            const d = data.delegates.find((item) => item.key === entry.key);
            const col =
              d?.status === 'error'
                ? dangerCol
                : d?.status === 'ok'
                  ? voteColor(d.action)
                  : warningCol;
            const start = entry.group.position.clone();
            const end = start.clone().normalize().multiplyScalar(-(1.5 + Math.random() * 0.2));
            const mid = start.clone().lerp(end, 0.5).add(new THREE.Vector3(0, 0.5 + Math.random() * 0.4, 0));
            activeParticles.push({
              slot: nextSlot % MAX_PARTICLES,
              start,
              mid,
              end,
              color: col.clone(),
              t0: t,
              dur: 0.5 + Math.random() * 0.25,
            });
            nextSlot += 1;
          } else if (mode === 'node' && nodeInfos.length > 0) {
            const node = nodeInfos[Math.floor(Math.random() * nodeInfos.length)];
            const vote = votesRef.current.get(node.id);
            const col = vote ? voteColor(vote.action) : node.tint;
            const start = node.pos.clone();
            const end = start.clone().normalize().multiplyScalar(-(1.5 + Math.random() * 0.2));
            const mid = start.clone().lerp(end, 0.5).add(new THREE.Vector3(0, 0.4 + Math.random() * 0.5, 0));
            const ambient = completed && !running;
            activeParticles.push({
              slot: nextSlot % MAX_PARTICLES,
              start,
              mid,
              end,
              color: col.clone(),
              t0: t,
              dur: ambient ? 1.7 + Math.random() * 0.6 : 0.62 + Math.random() * 0.42,
            });
            nextSlot += 1;
          }
        }
        if (spawnAcc > 4) spawnAcc = 4;

        const posAttr = pGeo.getAttribute('position') as THREE.BufferAttribute;
        const colAttr = pGeo.getAttribute('color') as THREE.BufferAttribute;
        // fade previously active slots first
        for (let i = activeParticles.length - 1; i >= 0; i -= 1) {
          const p = activeParticles[i];
          const raw = (t - p.t0) / p.dur;
          if (raw >= 1) {
            posAttr.setXYZ(p.slot, 0, -999, 0);
            colAttr.setXYZ(p.slot, 0, 0, 0);
            activeParticles.splice(i, 1);
            continue;
          }
          const e = raw * raw * (3 - 2 * raw);
          const inv = 1 - e;
          tempVec.set(0, 0, 0);
          tempVec.addScaledVector(p.start, inv * inv);
          tempVec.addScaledVector(p.mid, 2 * inv * e);
          tempVec.addScaledVector(p.end, e * e);
          posAttr.setXYZ(p.slot, tempVec.x, tempVec.y, tempVec.z);
          const fade = Math.pow(1 - raw, 1.05) * (0.85 + 0.15 * Math.sin(t * 24 + p.slot));
          tempCol.copy(p.color).multiplyScalar(fade);
          colAttr.setXYZ(p.slot, tempCol.r, tempCol.g, tempCol.b);
        }
        // Write colours for newly added particles not yet touched this frame.
        for (const p of activeParticles) {
          const raw = (t - p.t0) / p.dur;
          if (raw < 0.02) {
            const fade = 0.95;
            tempCol.copy(p.color).multiplyScalar(fade);
            colAttr.setXYZ(p.slot, tempCol.r, tempCol.g, tempCol.b);
          }
        }
        posAttr.needsUpdate = true;
        colAttr.needsUpdate = true;
      }

      // overlay labels + final render
      drawOverlay();
      renderer.render(scene, camera);
      if (first) {
        first = false;
        setReady(true);
      }
    };

    dirtyRef.current = true;
    raf = requestAnimationFrame(frame);

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
      canvas.removeEventListener('wheel', onWheel);
      canvas.removeEventListener('dblclick', onDblClick);
      canvas.removeEventListener('webglcontextlost', onContextLost);
      if (apiRef.current) apiRef.current = null;
      hitTestRef.current = null;
      clearDelegates();
      disposeTree(world);
      delegateBodyGeo.dispose();
      delegateRingGeo.dispose();
      delegateRing2Geo.dispose();
      renderer.dispose();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [themeVersion, worldKey]);

  // Re-render a static frame when reduced motion is active and data changes.
  useEffect(() => {
    dirtyRef.current = true;
  }, [
    reducedMotion,
    agents,
    delegates,
    phase,
    status,
    finalAction,
    selectedAgentId,
    autoRotate,
    showLabels,
  ]);

  // ---- pointer handlers (React events on the canvas) --------------------
  const updateTooltip = (mx: number, my: number) => {
    const hit = hitTestRef.current?.(mx, my) ?? null;
    const nextKey = hit?.hover?.key ?? '';
    if ((hoverRef.current?.key ?? '') !== nextKey) dirtyRef.current = true;
    hoverRef.current = hit ? hit.hover : null;
    const { w, h } = sizeRef.current;
    if (!hit) {
      setTooltip((prev) => (prev ? null : prev));
      return;
    }
    const tipW = 264;
    const tipH = 140;
    const tx = clamp(mx + 16, 8, Math.max(8, w - tipW - 8));
    const ty = clamp(my + 16, 8, Math.max(8, h - tipH - 8));
    const padded: TooltipState = { ...hit.target, x: tx, y: ty };
    setTooltip((prev) =>
      prev && prev.key === padded.key && Math.abs(prev.x - tx) < 4 && Math.abs(prev.y - ty) < 4 ? prev : padded
    );
  };

  const handlePointerDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    dragRef.current = {
      pointerId: e.pointerId,
      lastX: e.clientX,
      lastY: e.clientY,
      moved: false,
      pointerType: e.pointerType,
    };
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* ignore */
    }
    dirtyRef.current = true;
  };

  const handlePointerMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas) return;
    const rect = wrap.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const drag = dragRef.current;
    if (drag && drag.pointerId === e.pointerId) {
      const dx = e.clientX - drag.lastX;
      const dy = e.clientY - drag.lastY;
      if (!drag.moved && Math.hypot(e.clientX - drag.lastX, e.clientY - drag.lastY) > 4) {
        drag.moved = true;
      }
      if (drag.moved) {
        drag.lastX = e.clientX;
        drag.lastY = e.clientY;
        // Orbit: horizontal drag rotates around Y, vertical drag tilts elevation.
        canvas.style.cursor = 'grabbing';
        setTooltip((prev) => (prev ? null : prev));
        hoverRef.current = null;
        apiRef.current?.orbitBy(dx, dy);
      }
      return;
    }
    updateTooltip(mx, my);
    const hit = hoverRef.current;
    canvas.style.cursor = hit ? 'pointer' : 'grab';
  };

  const handlePointerUp = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    dragRef.current = null;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      /* ignore */
    }
    const canvas = canvasRef.current;
    if (drag.moved) {
      if (canvas) canvas.style.cursor = 'grab';
      dirtyRef.current = true;
      return;
    }
    // click (no drag): select hovered agent
    const hover = hoverRef.current;
    if (hover?.kind === 'agent' && onSelectRef.current) {
      onSelectRef.current(hover.id);
    }
    if (canvas) canvas.style.cursor = hover ? 'pointer' : 'grab';
  };

  const handlePointerLeave = () => {
    if (dragRef.current) return;
    if (hoverRef.current) dirtyRef.current = true;
    hoverRef.current = null;
    setTooltip((prev) => (prev ? null : prev));
  };

  // ---- fullscreen -------------------------------------------------------
  useEffect(() => {
    const onFs = () => setFullscreen(Boolean(document.fullscreenElement && document.fullscreenElement === wrapRef.current));
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, []);

  const toggleFullscreen = () => {
    const wrap = wrapRef.current;
    if (!wrap) return;
    if (document.fullscreenElement === wrap) {
      void document.exitFullscreen?.();
    } else {
      void wrap.requestFullscreen?.().catch(() => undefined);
    }
  };

  const focusSelected = () => {
    if (!selectedAgentId) return;
    setAutoRotate(false);
    apiRef.current?.focusSelected();
    dirtyRef.current = true;
  };

  const resetView = () => {
    setViewIndex(0);
    apiRef.current?.reset();
    dirtyRef.current = true;
  };

  const cycleView = () => {
    const next = (viewIndex + 1) % VIEW_PRESETS.length;
    setViewIndex(next);
    apiRef.current?.setView(next);
    dirtyRef.current = true;
  };

  // ---- accessible summary ----------------------------------------------
  const summary = useMemo(() => {
    const counts = { BUY: 0, SELL: 0, HOLD: 0 };
    for (const v of agents) counts[v.action] += 1;
    const okDelegates = delegates.filter((d) => d.status === 'ok').length;
    const base = `3D hive visualization: ${roster.length || guilds.reduce((n, g) => n + g.count, 0)} quant-lens agents in ${guilds.length} guilds and ${delegates.length} live LLM delegates. Status ${status}, phase ${phase}, ${progress}% complete.`;
    if (status === 'completed' && finalAction) {
      return `${base} Consensus ${finalAction} with ${Math.round((confidence ?? 0) * 100)}% model confidence. ${counts.BUY} buy, ${counts.SELL} sell, ${counts.HOLD} hold. ${okDelegates} delegate(s) responded. Drag to orbit, scroll to zoom; use the explorer below for the accessible agent list.`;
    }
    if (status === 'running') {
      return `${base} ${counts.BUY} buy, ${counts.SELL} sell, ${counts.HOLD} hold recorded so far; ${okDelegates} delegate(s) responded.`;
    }
    return `${base} Drag to orbit, scroll to zoom, hover a node for details, click to inspect in the explorer.`;
  }, [agents, confidence, delegates, finalAction, guilds, phase, progress, roster.length, status]);

  const viewName = VIEW_PRESETS[viewIndex % VIEW_PRESETS.length].name;

  return (
    <div
      ref={wrapRef}
      role="img"
      aria-label={summary}
      className="hive-3d relative h-[420px] w-full select-none overflow-hidden rounded-2xl sm:h-[480px] xl:h-[560px]"
      data-testid="community-hive"
      data-renderer="webgl-3d"
    >
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        className={`hive-3d-canvas absolute inset-0 block h-full w-full${ready ? ' is-ready' : ''}`}
        style={{ touchAction: 'pan-y', cursor: 'grab' }}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onPointerLeave={handlePointerLeave}
      />
      <canvas ref={overlayRef} aria-hidden="true" className="pointer-events-none absolute inset-0 z-10 block h-full w-full" />

      {/* Central HUD rendered in HTML for crisp, theme-aware typography */}
      <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
        <div
          className="hive-core flex aspect-square flex-col items-center justify-center rounded-full text-center"
          style={{ width: 'clamp(104px, 30%, 140px)' }}
        >
          {children}
        </div>
      </div>

      {/* 3D toolbar */}
      <div
        className="absolute right-2.5 top-2.5 z-30 flex items-center gap-0.5 rounded-xl border border-border/70 bg-base/65 p-1 shadow-lg backdrop-blur-md"
        role="toolbar"
        aria-label="3D hive view controls"
      >
        <ToolbarButton label="Zoom in" onClick={() => apiRef.current?.zoomBy(0.86)}>
          <ZoomIn size={13} aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton label="Zoom out" onClick={() => apiRef.current?.zoomBy(1.16)}>
          <ZoomOut size={13} aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton
          label={reducedMotion ? 'Auto-rotate disabled (reduced motion)' : autoRotate ? 'Pause auto-rotate' : 'Resume auto-rotate'}
          pressed={autoRotate && !reducedMotion}
          disabled={reducedMotion}
          onClick={() => setAutoRotate((v) => !v)}
        >
          {autoRotate && !reducedMotion ? <Pause size={13} aria-hidden="true" /> : <Play size={13} aria-hidden="true" />}
        </ToolbarButton>
        <ToolbarButton
          label={showLabels ? 'Hide 3D labels' : 'Show 3D labels'}
          pressed={showLabels}
          onClick={() => setShowLabels((v) => !v)}
        >
          {showLabels ? <Eye size={13} aria-hidden="true" /> : <EyeOff size={13} aria-hidden="true" />}
        </ToolbarButton>
        <ToolbarButton label="Focus selected agent" disabled={!selectedAgentId} onClick={focusSelected}>
          <Crosshair size={13} aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton label={`Camera view: ${viewName} — click to cycle`} onClick={cycleView}>
          <span className="font-mono text-[8px] font-bold uppercase leading-none tracking-tight">
            {VIEW_PRESETS[viewIndex % VIEW_PRESETS.length].short}
          </span>
        </ToolbarButton>
        <ToolbarButton label="Reset 3D view" onClick={resetView}>
          <RotateCcw size={13} aria-hidden="true" />
        </ToolbarButton>
        <ToolbarButton label={fullscreen ? 'Exit fullscreen' : 'Fullscreen'} pressed={fullscreen} onClick={toggleFullscreen}>
          {fullscreen ? <Minimize2 size={13} aria-hidden="true" /> : <Maximize2 size={13} aria-hidden="true" />}
        </ToolbarButton>
      </div>

      {/* Interaction hint */}
      <div className="pointer-events-none absolute bottom-2.5 left-2.5 z-20 hidden items-center gap-1.5 rounded-full border border-border/60 bg-base/60 px-2.5 py-1 font-mono text-[9px] uppercase tracking-wider text-gray-500 backdrop-blur sm:flex">
        <span className="h-1.5 w-1.5 rounded-full bg-accent/80" aria-hidden="true" />
        {reducedMotion ? (
          <span>Static reduced-motion view · drag to orbit</span>
        ) : (
          <span>Drag to orbit · scroll to zoom · double-click reset · {viewName} view</span>
        )}
      </div>

      {tooltip && (
        <div
          className="pointer-events-none absolute z-40 w-[264px] rounded-xl border border-border/80 bg-surface/95 p-2.5 text-left shadow-2xl backdrop-blur-xl"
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
          <div className="mt-1.5 font-mono text-[8px] uppercase tracking-wider text-gray-500">
            {tooltip.key.startsWith('agent:') ? 'Click to inspect in explorer' : 'Live LLM delegate'}
          </div>
        </div>
      )}
    </div>
  );
}

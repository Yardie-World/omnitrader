'use strict';

/** Shadow-DOM styles for the floating analyzer panel (fully isolated from host pages). */
(() => {
  const OT = (globalThis.__otAnalyzer = globalThis.__otAnalyzer || {});
  if (OT.PANEL_CSS) return;

  OT.PANEL_CSS = `
:host { all: initial; }
* { box-sizing: border-box; }
.wrap {
  position: fixed; top: 84px; right: 20px; width: 382px; max-width: calc(100vw - 20px);
  max-height: calc(100vh - 28px); z-index: 2147483000;
  font-family: Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif;
  font-size: 12.5px; line-height: 1.4; color: #e7ecf3; -webkit-font-smoothing: antialiased;
}
.card {
  display: flex; flex-direction: column; max-height: calc(100vh - 28px);
  background: linear-gradient(180deg, rgba(17,23,34,0.97), rgba(11,15,23,0.97));
  border: 1px solid rgba(148,163,184,0.22); border-radius: 16px;
  box-shadow: 0 18px 50px rgba(0,0,0,0.55), 0 0 0 1px rgba(0,0,0,0.35);
  backdrop-filter: blur(14px); overflow: hidden;
}
.wrap.collapsed { width: auto; }
.wrap.collapsed .card { max-height: none; }
.wrap.collapsed .body, .wrap.collapsed .subbar { display: none; }
.wrap.collapsed .card { flex-direction: row; align-items: center; border-radius: 999px; }
.wrap.collapsed .head { border-bottom: 0; padding: 7px 10px 7px 12px; gap: 8px; }
.wrap.collapsed .title { max-width: 220px; }
.wrap.collapsed .head-actions .hide-collapsed { display: none; }
.head {
  display: flex; align-items: center; gap: 8px; padding: 10px 10px 9px 12px;
  border-bottom: 1px solid rgba(148,163,184,0.14); cursor: grab; user-select: none;
  background: linear-gradient(90deg, rgba(245,196,81,0.10), rgba(245,196,81,0) 55%);
}
.head.dragging { cursor: grabbing; }
.logo {
  width: 22px; height: 22px; border-radius: 7px; flex: 0 0 auto;
  background: linear-gradient(135deg, #f5c451, #d99a1e); color: #14110a;
  display: grid; place-items: center; font-weight: 800; font-size: 10px; letter-spacing: -0.4px;
}
.title { font-weight: 700; font-size: 12.5px; letter-spacing: 0.1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.paper-pill {
  font-size: 9.5px; font-weight: 700; letter-spacing: 0.6px; text-transform: uppercase;
  color: #f5c451; border: 1px solid rgba(245,196,81,0.4); background: rgba(245,196,81,0.10);
  border-radius: 999px; padding: 1px 6px; flex: 0 0 auto;
}
.spacer { flex: 1 1 auto; min-width: 0; }
.icon-btn {
  appearance: none; border: 0; background: transparent; color: #94a3b8; cursor: pointer;
  width: 24px; height: 24px; border-radius: 7px; display: grid; place-items: center;
  font-size: 14px; line-height: 1; padding: 0; flex: 0 0 auto;
}
.icon-btn:hover { background: rgba(148,163,184,0.16); color: #f8fafc; }
.icon-btn:focus-visible, .btn:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid #f5c451; outline-offset: 1px; }
.spin { display: inline-block; animation: spin 0.9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.subbar {
  display: flex; align-items: center; gap: 6px; padding: 8px 10px 8px 12px;
  border-bottom: 1px solid rgba(148,163,184,0.12); background: rgba(255,255,255,0.015);
}
.symbol-input {
  flex: 1 1 auto; min-width: 0; background: #0b111c; color: #f8fafc; border: 1px solid rgba(148,163,184,0.28);
  border-radius: 8px; padding: 5px 8px; font-size: 12px; font-weight: 700; letter-spacing: 0.3px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; text-transform: uppercase;
}
.symbol-input::placeholder { color: #64748b; font-weight: 500; }
.tag {
  font-size: 10px; color: #94a3b8; border: 1px solid rgba(148,163,184,0.25); border-radius: 6px;
  padding: 2px 6px; white-space: nowrap; max-width: 110px; overflow: hidden; text-overflow: ellipsis;
}
.tag.auto.on { color: #86efac; border-color: rgba(134,239,172,0.35); background: rgba(134,239,172,0.08); }
.tag.btn-like { cursor: pointer; appearance: none; background: transparent; }
.body { overflow-y: auto; padding: 10px 12px 12px; scrollbar-width: thin; scrollbar-color: rgba(148,163,184,0.35) transparent; }
.body::-webkit-scrollbar { width: 7px; }
.body::-webkit-scrollbar-thumb { background: rgba(148,163,184,0.3); border-radius: 999px; }
.section { padding: 9px 0; border-bottom: 1px solid rgba(148,163,184,0.10); }
.section:last-child { border-bottom: 0; padding-bottom: 2px; }
.section-title { font-size: 10px; font-weight: 700; letter-spacing: 0.8px; text-transform: uppercase; color: #7c8ba1; margin-bottom: 6px; display: flex; align-items: center; gap: 6px; }
.hero { display: flex; align-items: flex-start; gap: 10px; }
.price-col { flex: 1 1 auto; min-width: 0; }
.price { font-size: 27px; font-weight: 750; letter-spacing: -0.5px; line-height: 1.08; font-variant-numeric: tabular-nums; color: #f8fafc; }
.price small { font-size: 12px; font-weight: 600; color: #94a3b8; margin-left: 4px; letter-spacing: 0; }
.price-meta { margin-top: 4px; display: flex; flex-wrap: wrap; gap: 4px 8px; color: #94a3b8; font-size: 11px; align-items: center; }
.chg.up { color: #4ade80; } .chg.down { color: #f87171; }
.chg { font-weight: 700; font-variant-numeric: tabular-nums; }
.badge {
  display: inline-flex; align-items: center; gap: 5px; font-size: 10px; font-weight: 700;
  letter-spacing: 0.5px; text-transform: uppercase; border-radius: 999px; padding: 3px 8px; white-space: nowrap;
}
.badge.buy { color: #4ade80; background: rgba(74,222,128,0.12); border: 1px solid rgba(74,222,128,0.35); }
.badge.sell { color: #f87171; background: rgba(248,113,113,0.12); border: 1px solid rgba(248,113,113,0.35); }
.badge.hold { color: #cbd5e1; background: rgba(148,163,184,0.12); border: 1px solid rgba(148,163,184,0.3); }
.live-pill { font-size: 9.5px; font-weight: 700; border-radius: 999px; padding: 2px 7px; text-transform: uppercase; letter-spacing: 0.5px; border: 1px solid transparent; }
.live-pill.live { color: #4ade80; background: rgba(74,222,128,0.12); border-color: rgba(74,222,128,0.35); }
.live-pill.delayed, .live-pill.recent { color: #fbbf24; background: rgba(251,191,36,0.12); border-color: rgba(251,191,36,0.35); }
.live-pill.stale, .live-pill.closed, .live-pill.unknown { color: #94a3b8; background: rgba(148,163,184,0.12); border-color: rgba(148,163,184,0.3); }
.dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; display: inline-block; }
.pulse { animation: pulse 1.6s ease-in-out infinite; }
@keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.35; } }
.signal-card { background: rgba(255,255,255,0.03); border: 1px solid rgba(148,163,184,0.14); border-radius: 11px; padding: 9px 10px; }
.signal-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.signal-label { font-weight: 700; font-size: 13px; }
.signal-summary { margin-top: 6px; color: #b6c2d4; font-size: 11.5px; }
.meter { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 12px; margin-top: 8px; }
.meter-row { font-size: 10.5px; color: #8b9bb0; }
.meter-bar { height: 4px; border-radius: 999px; background: rgba(148,163,184,0.16); margin-top: 3px; overflow: hidden; }
.meter-fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, #d99a1e, #f5c451); }
.meter-fill.neg { background: linear-gradient(90deg, #ef4444, #f87171); }
.meter-fill.mid { background: linear-gradient(90deg, #64748b, #94a3b8); }
.tf-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 5px; margin-top: 8px; }
.tf-cell { border: 1px solid rgba(148,163,184,0.16); border-radius: 8px; padding: 4px 4px; text-align: center; background: rgba(255,255,255,0.02); }
.tf-cell .tf { font-size: 9.5px; color: #8b9bb0; display: block; }
.tf-cell .act { font-size: 10.5px; font-weight: 800; letter-spacing: 0.3px; }
.tf-cell .act.buy { color: #4ade80; } .tf-cell .act.sell { color: #f87171; } .tf-cell .act.hold { color: #cbd5e1; }
.tf-cell .tfnote { display: block; font-size: 9px; color: #64748b; margin-top: 1px; }
.chips { display: flex; flex-wrap: wrap; gap: 4px; }
.chip {
  appearance: none; border: 1px solid rgba(148,163,184,0.22); background: transparent; color: #94a3b8;
  border-radius: 7px; font-size: 10.5px; font-weight: 600; padding: 3px 7px; cursor: pointer;
}
.chip:hover { color: #e2e8f0; border-color: rgba(148,163,184,0.45); }
.chip.active { color: #14110a; background: #f5c451; border-color: #f5c451; font-weight: 800; }
.levels-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 10px; }
.level-box { background: rgba(255,255,255,0.025); border: 1px solid rgba(148,163,184,0.12); border-radius: 9px; padding: 6px 8px; }
.level-box h4 { margin: 0 0 4px; font-size: 9.5px; font-weight: 700; letter-spacing: 0.5px; text-transform: uppercase; color: #8b9bb0; }
.level-row { display: flex; justify-content: space-between; gap: 6px; font-size: 11px; padding: 1px 0; font-variant-numeric: tabular-nums; }
.level-row .k { color: #64748b; font-size: 9.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.level-row .v.res { color: #f87171; } .level-row .v.sup { color: #4ade80; }
.plan { margin-top: 7px; background: rgba(245,196,81,0.05); border: 1px dashed rgba(245,196,81,0.3); border-radius: 9px; padding: 7px 8px; }
.plan-head { display: flex; justify-content: space-between; font-size: 10px; color: #c9a64a; font-weight: 700; letter-spacing: 0.3px; text-transform: uppercase; margin-bottom: 4px; }
.plan-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px 6px; }
.plan-cell .k { font-size: 9px; color: #8b9bb0; display: block; }
.plan-cell .v { font-size: 11px; font-weight: 700; font-variant-numeric: tabular-nums; color: #f1f5f9; }
.insights { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 5px; }
.insights li { position: relative; padding-left: 12px; color: #c3cedd; font-size: 11.5px; }
.insights li::before { content: ""; position: absolute; left: 2px; top: 6px; width: 4px; height: 4px; border-radius: 50%; background: #f5c451; }
.factor-row { display: flex; align-items: center; gap: 7px; padding: 2px 0; font-size: 11px; }
.factor-row .fl { flex: 0 0 128px; color: #94a3b8; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.factor-row .fbar { flex: 1 1 auto; height: 4px; background: rgba(148,163,184,0.14); border-radius: 999px; position: relative; overflow: hidden; }
.factor-row .fbar span { position: absolute; top: 0; bottom: 0; left: 50%; background: #64748b; border-radius: 999px; }
.factor-row .fbar span.pos { background: #4ade80; } .factor-row .fbar span.neg { background: #f87171; }
.factor-row .fv { flex: 0 0 42px; text-align: right; font-variant-numeric: tabular-nums; color: #cbd5e1; font-size: 10.5px; }
.news-item { display: block; padding: 4px 0; border-top: 1px solid rgba(148,163,184,0.08); text-decoration: none; color: #d5deea; font-size: 11.5px; }
.news-item:first-of-type { border-top: 0; }
.news-item:hover .news-title { color: #f5c451; text-decoration: underline; }
.news-title { display: block; }
.news-meta { font-size: 9.5px; color: #64748b; margin-top: 1px; }
.kv { display: flex; gap: 6px; align-items: baseline; font-size: 11.5px; color: #b6c2d4; padding: 2px 0; }
.kv .k { color: #7c8ba1; flex: 0 0 auto; font-size: 10.5px; }
.risk-note { margin-top: 5px; font-size: 11px; color: #fbbf24; background: rgba(251,191,36,0.07); border: 1px solid rgba(251,191,36,0.22); border-radius: 8px; padding: 5px 7px; }
.notes { margin: 0; padding: 0; list-style: none; }
.notes li { font-size: 10.5px; color: #fbbf24; padding: 2px 0; }
.empty { color: #8b9bb0; font-size: 11.5px; padding: 4px 0; }
.error-box { background: rgba(248,113,113,0.08); border: 1px solid rgba(248,113,113,0.3); border-radius: 10px; padding: 10px; color: #fecaca; font-size: 12px; }
.error-box .hint { color: #fca5a5; font-size: 11px; margin-top: 4px; }
.auth-box { background: rgba(245,196,81,0.07); border: 1px solid rgba(245,196,81,0.28); border-radius: 10px; padding: 10px; font-size: 12px; color: #f3e3b5; }
.auth-box strong { display: block; margin-bottom: 3px; color: #f5c451; }
.btn {
  appearance: none; border: 1px solid rgba(148,163,184,0.3); background: rgba(255,255,255,0.05); color: #e7ecf3;
  border-radius: 8px; padding: 5px 10px; font-size: 11.5px; font-weight: 600; cursor: pointer; margin-top: 7px;
}
.btn:hover { background: rgba(255,255,255,0.1); }
.btn.gold { background: #f5c451; border-color: #f5c451; color: #14110a; font-weight: 700; }
.btn.gold:hover { background: #f7cf6d; }
.loading { display: flex; align-items: center; gap: 8px; color: #94a3b8; font-size: 12px; padding: 14px 2px; }
.skeleton { height: 10px; border-radius: 6px; background: linear-gradient(90deg, rgba(148,163,184,0.10), rgba(148,163,184,0.22), rgba(148,163,184,0.10)); background-size: 200% 100%; animation: shimmer 1.2s linear infinite; margin: 7px 0; }
@keyframes shimmer { to { background-position: -200% 0; } }
.footer { padding: 8px 12px 10px; border-top: 1px solid rgba(148,163,184,0.12); background: rgba(0,0,0,0.18); }
.disc { font-size: 9.5px; color: #7c8ba1; line-height: 1.4; }
.foot-row { display: flex; align-items: center; gap: 8px; margin-top: 5px; font-size: 10px; color: #64748b; flex-wrap: wrap; }
.foot-row a { color: #c9a64a; text-decoration: none; }
.foot-row a:hover { text-decoration: underline; }
.page-delta { color: #94a3b8; font-size: 10.5px; }
.page-delta b { color: #fbbf24; font-weight: 700; }
button { font-family: inherit; }
`;
})();

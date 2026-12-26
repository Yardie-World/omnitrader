import { useCallback, useState } from 'react';
import type { ChartInterval, Drawing } from '../types';
import { loadJSON, saveJSON } from '../lib/format';

const MAX_HISTORY = 100;

export function drawingsStorageKey(symbol: string, interval: ChartInterval): string {
  return `omnitrader_chart_drawings_v1:${symbol}:${interval}`;
}

interface HistoryState {
  key: string;
  past: Drawing[][];
  present: Drawing[];
  future: Drawing[][];
}

export interface DrawingsApi {
  drawings: Drawing[];
  addDrawing: (d: Drawing) => void;
  updateDrawing: (d: Drawing, pushHistory?: boolean) => void;
  /** Merge a partial patch into the latest stored version of one drawing. */
  patchDrawing: (id: string, patch: Partial<Drawing>, pushHistory?: boolean) => void;
  removeDrawing: (id: string) => void;
  clearDrawings: () => void;
  undo: () => void;
  redo: () => void;
  canUndo: boolean;
  canRedo: boolean;
  beginChange: () => void;
}

function loadDrawings(key: string): Drawing[] {
  const raw = loadJSON<unknown>(key, []);
  if (!Array.isArray(raw)) return [];
  // Defensive shape check: ignore corrupted / legacy entries.
  return raw.filter(
    (d): d is Drawing =>
      !!d &&
      typeof d === 'object' &&
      typeof (d as Drawing).id === 'string' &&
      typeof (d as Drawing).type === 'string' &&
      Array.isArray((d as Drawing).points) &&
      (d as Drawing).points.every(
        (p) => p && typeof p.offset === 'number' && typeof p.price === 'number',
      ),
  );
}

function freshState(key: string): HistoryState {
  return { key, past: [], present: loadDrawings(key), future: [] };
}

/**
 * Per symbol+interval drawing store with undo/redo history, persisted to
 * localStorage. Drags call `beginChange()` once (snapshots the present into
 * the undo stack) and then `updateDrawing(d, false)` for each live move.
 */
export function useDrawings(symbol: string, interval: ChartInterval): DrawingsApi {
  const key = drawingsStorageKey(symbol, interval);
  const [state, setState] = useState<HistoryState>(() => freshState(key));

  // Switching symbol/interval swaps to that key's own drawing set.
  if (state.key !== key) {
    setState(freshState(key));
  }

  const active: HistoryState = state.key === key ? state : freshState(key);

  const commit = useCallback(
    (updater: (present: Drawing[]) => Drawing[], recordHistory: boolean) => {
      setState((prev) => {
        const base = prev.key === key ? prev : freshState(key);
        const next = updater(base.present);
        if (next === base.present && recordHistory) return base;
        const past = recordHistory
          ? [...base.past, base.present].slice(-MAX_HISTORY)
          : base.past;
        saveJSON(key, next);
        return { key, past, present: next, future: recordHistory ? [] : base.future };
      });
    },
    [key],
  );

  const beginChange = useCallback(() => {
    setState((prev) => {
      const base = prev.key === key ? prev : freshState(key);
      return {
        key,
        past: [...base.past, base.present].slice(-MAX_HISTORY),
        present: base.present,
        future: [],
      };
    });
  }, [key]);

  const addDrawing = useCallback(
    (d: Drawing) => commit((present) => [...present, d], true),
    [commit],
  );

  const updateDrawing = useCallback(
    (d: Drawing, pushHistory = true) =>
      commit(
        (present) => {
          let changed = false;
          const next = present.map((x) => {
            if (x.id !== d.id) return x;
            changed = true;
            return d;
          });
          return changed ? next : present;
        },
        pushHistory,
      ),
    [commit],
  );

  const patchDrawing = useCallback(
    (id: string, patch: Partial<Drawing>, pushHistory = true) =>
      commit((present) => {
        let changed = false;
        const next = present.map((x) => {
          if (x.id !== id) return x;
          changed = true;
          return { ...x, ...patch };
        });
        return changed ? next : present;
      }, pushHistory),
    [commit],
  );

  const removeDrawing = useCallback(
    (id: string) => commit((present) => present.filter((x) => x.id !== id), true),
    [commit],
  );

  const clearDrawings = useCallback(
    () => commit((present) => (present.length ? [] : present), true),
    [commit],
  );

  const undo = useCallback(() => {
    setState((prev) => {
      const base = prev.key === key ? prev : freshState(key);
      if (base.past.length === 0) return base;
      const previous = base.past[base.past.length - 1];
      saveJSON(key, previous);
      return {
        key,
        past: base.past.slice(0, -1),
        present: previous,
        future: [base.present, ...base.future].slice(0, MAX_HISTORY),
      };
    });
  }, [key]);

  const redo = useCallback(() => {
    setState((prev) => {
      const base = prev.key === key ? prev : freshState(key);
      if (base.future.length === 0) return base;
      const [next, ...rest] = base.future;
      saveJSON(key, next);
      return {
        key,
        past: [...base.past, base.present].slice(-MAX_HISTORY),
        present: next,
        future: rest,
      };
    });
  }, [key]);

  return {
    drawings: active.present,
    addDrawing,
    updateDrawing,
    patchDrawing,
    removeDrawing,
    clearDrawings,
    undo,
    redo,
    canUndo: active.past.length > 0,
    canRedo: active.future.length > 0,
    beginChange,
  };
}

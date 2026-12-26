import { create } from 'zustand';
import { apiHelpers } from '../lib/api';

export type AccountMode = 'demo' | 'real';

export interface AccountChecklistItem {
  id: string;
  label: string;
  done: boolean;
  detail: string;
}

export interface AccountPlatform {
  id: string;
  label: string;
  recommended: boolean;
  link_label?: string;
  docs: string;
  assets: string;
  deposit: string;
  availability: string;
  selected?: boolean;
  live_connected?: boolean;
}

export interface DemoAccountInfo {
  ready: boolean;
  broker: string;
  broker_label: string;
  simulated: boolean;
  starting_cash: number;
  description: string;
}

export interface RealAccountInfo {
  ready: boolean;
  armed: boolean;
  arm_reason: string;
  broker: string;
  broker_label: string;
  live_endpoint: boolean;
  configured: boolean;
  dry_run: boolean;
  order_confirmation_required: boolean;
  checklist: AccountChecklistItem[];
  blockers: string[];
}

export interface AccountModeInfo {
  mode: AccountMode;
  saved_mode: AccountMode | null;
  modes: Array<{ id: AccountMode | string; label: string; short: string; ready: boolean }>;
  demo: DemoAccountInfo;
  real: RealAccountInfo;
  platforms: AccountPlatform[];
  notice: string;
  restart_required_note: string;
}

interface AccountStore {
  mode: AccountMode;
  info: AccountModeInfo | null;
  loading: boolean;
  error: string | null;
  fetchInfo: () => Promise<AccountModeInfo | null>;
  setMode: (mode: AccountMode) => Promise<AccountModeInfo>;
  reset: () => void;
}

// Monotonic request id: if the user clicks Demo then Real quickly, only the
// newest response may update the store (the older reply is ignored).
let accountRequestSeq = 0;

export const useAccountStore = create<AccountStore>((set, get) => ({
  mode: 'demo',
  info: null,
  loading: false,
  error: null,

  fetchInfo: async () => {
    if (get().loading) return get().info;
    const seq = ++accountRequestSeq;
    set({ loading: true, error: null });
    try {
      const res = await apiHelpers.executionAccounts();
      const info = res.data as AccountModeInfo;
      if (seq !== accountRequestSeq) return info;
      set({
        info,
        mode: info.mode === 'real' ? 'real' : 'demo',
        loading: false,
        error: null,
      });
      return info;
    } catch {
      if (seq === accountRequestSeq) set({ loading: false, error: 'Could not load account mode.' });
      return null;
    }
  },

  setMode: async (mode) => {
    const seq = ++accountRequestSeq;
    set({ loading: true, error: null });
    try {
      const res = await apiHelpers.setExecutionAccountMode(mode);
      const info = res.data as AccountModeInfo;
      if (seq === accountRequestSeq) {
        set({
          info,
          mode: info.mode === 'real' ? 'real' : 'demo',
          loading: false,
          error: null,
        });
      }
      return info;
    } catch (err) {
      if (seq === accountRequestSeq) set({ loading: false });
      throw err;
    }
  },

  reset: () => {
    accountRequestSeq++;
    set({ mode: 'demo', info: null, loading: false, error: null });
  },
}));

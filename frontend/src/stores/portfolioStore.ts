import { create } from 'zustand';
import { api } from '../lib/api';
import { Position, Trade } from '../types';

interface PortfolioStore {
  positions: Position[];
  trades: Trade[];
  loading: boolean;
  fetchPositions: () => Promise<void>;
  fetchTrades: () => Promise<void>;
}

export const usePortfolioStore = create<PortfolioStore>((set) => ({
  positions: [],
  trades: [],
  loading: false,

  fetchPositions: async () => {
    set({ loading: true });
    try {
      const res = await api.get('/portfolio/positions');
      set({ positions: res.data, loading: false });
    } catch {
      set({ loading: false });
    }
  },

  fetchTrades: async () => {
    const res = await api.get('/portfolio/trades');
    set({ trades: res.data });
  },
}));
import { create } from 'zustand';
import { api } from '../lib/api';

interface MarketStore {
  quotes: Record<string, any>;
  loading: boolean;
  fetchQuote: (symbol: string) => Promise<void>;
  fetchOHLCV: (symbol: string, start: string, end: string, interval?: string) => Promise<any>;
}

export const useMarketStore = create<MarketStore>((set) => ({
  quotes: {},
  loading: false,

  fetchQuote: async (symbol) => {
    set({ loading: true });
    try {
      const res = await api.get(`/market/quote?symbol=${symbol}`);
      set((state) => ({
        quotes: { ...state.quotes, [symbol]: res.data },
        loading: false,
      }));
    } catch {
      set({ loading: false });
    }
  },

  fetchOHLCV: async (symbol, start, end, interval = '1d') => {
    const res = await api.get(`/market/ohlcv?symbol=${symbol}&start=${start}&end=${end}&interval=${interval}`);
    return res.data;
  },
}));
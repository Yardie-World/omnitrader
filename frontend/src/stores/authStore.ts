import { create } from 'zustand';
import { api } from '../lib/api';
import { User } from '../types';

interface AuthStore {
  user: User | null;
  token: string | null;
  isAuthenticated: boolean;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  register: (username: string, email: string, password: string) => Promise<void>;
  logout: () => void;
  checkAuth: () => Promise<void>;
}

export const useAuthStore = create<AuthStore>((set) => ({
  user: null,
  token: localStorage.getItem('omnitrader_token'),
  isAuthenticated: !!localStorage.getItem('omnitrader_token'),
  loading: false,

  login: async (username, password) => {
    set({ loading: true });
    try {
      const res = await api.post('/auth/login', { username, password });
      const token = res.data.access_token;
      localStorage.setItem('omnitrader_token', token);
      // Verify the token can actually fetch the user before admitting the app;
      // otherwise a failed /me would leave isAuthenticated=true with user=null.
      const userRes = await api.get('/auth/me');
      set({ token, user: userRes.data, isAuthenticated: true, loading: false });
    } catch (err: any) {
      localStorage.removeItem('omnitrader_token');
      set({ token: null, user: null, isAuthenticated: false, loading: false });
      throw err;
    }
  },

  register: async (username, email, password) => {
    set({ loading: true });
    try {
      await api.post('/auth/register', { username, email, password });
      set({ loading: false });
    } catch (err: any) {
      set({ loading: false });
      throw err;
    }
  },

  logout: () => {
    localStorage.removeItem('omnitrader_token');
    set({ user: null, token: null, isAuthenticated: false });
  },

  checkAuth: async () => {
    const token = localStorage.getItem('omnitrader_token');
    if (!token) {
      set({ isAuthenticated: false, user: null });
      return;
    }
    try {
      const res = await api.get('/auth/me');
      set({ user: res.data, isAuthenticated: true });
    } catch {
      localStorage.removeItem('omnitrader_token');
      set({ user: null, isAuthenticated: false });
    }
  },
}));

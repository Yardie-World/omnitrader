import { create } from 'zustand';
import { api } from '../lib/api';
import { Agent } from '../types';

interface AgentStore {
  agents: Agent[];
  loading: boolean;
  error: string | null;
  fetchAgents: () => Promise<void>;
  createAgent: (data: { name: string; agent_type: string; config?: any }) => Promise<Agent>;
  updateAgent: (id: string, data: { name?: string; config?: Record<string, any> }) => Promise<Agent>;
  startAgent: (id: string) => Promise<void>;
  stopAgent: (id: string) => Promise<void>;
  deleteAgent: (id: string) => Promise<void>;
  getAgentSignal: (id: string, symbol: string) => Promise<any>;
}

export const useAgentStore = create<AgentStore>((set) => ({
  agents: [],
  loading: false,
  error: null,

  fetchAgents: async () => {
    set({ loading: true });
    try {
      const res = await api.get('/agents');
      set({ agents: res.data, loading: false, error: null });
    } catch (error: any) {
      set({ loading: false, error: error.message });
    }
  },

  createAgent: async (data) => {
    const res = await api.post('/agents/create', data);
    set((state) => ({ agents: [...state.agents, res.data] }));
    return res.data;
  },

  updateAgent: async (id, data) => {
    const res = await api.patch(`/agents/${id}`, data);
    set((state) => ({
      agents: state.agents.map((a) => (a.id === id ? { ...a, ...res.data } : a)),
    }));
    return res.data;
  },

  startAgent: async (id) => {
    await api.post(`/agents/${id}/start`);
    set((state) => ({
      agents: state.agents.map((a) =>
        a.id === id ? { ...a, status: 'starting' } : a
      ),
    }));
  },

  stopAgent: async (id) => {
    await api.post(`/agents/${id}/stop`);
    set((state) => ({
      agents: state.agents.map((a) =>
        a.id === id ? { ...a, status: 'stopping' } : a
      ),
    }));
  },

  deleteAgent: async (id) => {
    await api.delete(`/agents/${id}`);
    set((state) => ({
      agents: state.agents.filter((a) => a.id !== id),
    }));
  },

  getAgentSignal: async (id, symbol) => {
    const res = await api.post(`/agents/${id}/signal`, { symbol });
    return res.data;
  },
}));
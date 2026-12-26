import { useAgentStore } from '../stores/agentStore';

export function useAgents() {
  const {
    agents,
    loading,
    error,
    fetchAgents,
    createAgent,
    startAgent,
    stopAgent,
    deleteAgent,
    getAgentSignal,
  } = useAgentStore();

  return {
    agents,
    loading,
    error,
    fetchAgents,
    createAgent,
    startAgent,
    stopAgent,
    deleteAgent,
    getAgentSignal,
  };
}
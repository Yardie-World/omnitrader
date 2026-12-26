import { useNavigate } from 'react-router-dom';
import { Card } from '../ui/Card';
import { Button } from '../ui/Button';

export default function AgentSettings() {
  const navigate = useNavigate();

  return (
    <Card title="Agent Defaults">
      <div className="space-y-3 text-sm text-gray-300">
        <p>
          Providers and models are chosen per agent, so every agent can use a different endpoint
          (OpenAI, Anthropic, OpenRouter, a local model, or your own gateway).
        </p>
        <ol className="list-decimal space-y-1 pl-5 text-xs text-gray-400">
          <li>Add one or more endpoints under <span className="text-gray-200">AI Providers</span> and mark one as default.</li>
          <li>Open the Agents page, click <span className="text-gray-200">Create Agent</span>, and pick a strategy and tickers.</li>
          <li>Choose a provider (or leave Default), optionally enable <span className="text-gray-200">Ask this AI provider to review each signal</span>, and save.</li>
          <li>Click <span className="text-gray-200">Run Signal</span> on an agent to see the engine signal and the AI review.</li>
        </ol>
        <Button variant="secondary" onClick={() => navigate('/agents')}>
          Go to Agents
        </Button>
      </div>
    </Card>
  );
}

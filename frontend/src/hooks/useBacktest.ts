import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';

export function useBacktest() {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  // `mounted` is reset to true inside the effect so React 18 StrictMode's
  // mount -> cleanup -> remount cycle cannot leave it stuck at false.
  const mounted = useRef(true);
  // Monotonic run id: a slow poll from a previous run can never overwrite the
  // result of a newer run.
  const runSeq = useRef(0);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const poll = async (backtestId: string, seq: number, attempts = 60) => {
    for (let i = 0; i < attempts; i++) {
      if (!mounted.current || seq !== runSeq.current) return;
      const r = await api.get(`/backtest/result/${backtestId}`);
      if (!mounted.current || seq !== runSeq.current) return;
      const status = r.data.status;
      if (status === 'completed' || status === 'failed') {
        setResult(r.data.result ?? { error: 'no result' });
        setLoading(false);
        return;
      }
      await new Promise((res) => setTimeout(res, 1500));
    }
    if (mounted.current && seq === runSeq.current) {
      setError('Timed out waiting for backtest');
      setLoading(false);
    }
  };

  const run = useCallback(async (params: any) => {
    const seq = ++runSeq.current;
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      if (params.mode === 'walk_forward') {
        const res = await api.post('/backtest/walk-forward', {
          symbol: params.assets?.[0] || 'AAPL',
          strategy: params.strategy,
          start_date: params.start_date,
          end_date: params.end_date,
          initial_capital: params.initial_capital,
          n_splits: params.n_splits ?? 5,
        });
        if (mounted.current && seq === runSeq.current) {
          setResult(res.data);
          setLoading(false);
        }
        return res.data;
      }
      const res = await api.post('/backtest/run', params);
      const backtestId = res.data.backtest_id;
      const immediate = await api.get(`/backtest/result/${backtestId}`);
      if (!mounted.current || seq !== runSeq.current) return immediate.data.result;
      if (immediate.data.status === 'completed') {
        setResult(immediate.data.result);
        setLoading(false);
        return immediate.data.result;
      }
      await poll(backtestId, seq);
    } catch (err: any) {
      // Surface the failure through `error` instead of re-throwing, which
      // callers were not awaiting and which produced unhandled rejections.
      if (mounted.current && seq === runSeq.current) {
        setError(err?.response?.data?.detail || err.message);
        setLoading(false);
      }
    }
  }, []);

  return { run, loading, result, error };
}

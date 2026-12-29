import { useCallback, useEffect, useRef, useState } from 'react';
import { apiHelpers } from '../lib/api';
import { errorDetail } from './useLLMProviders';
import type {
  AdvancedBacktestRequest,
  BacktestResult,
  WalkForwardRequest,
} from '../types/backtest';

/**
 * Runs backtests against the API. Advanced (event-driven) and walk-forward
 * evaluations are synchronous server-side calls; each run gets a monotonic id
 * so a slow response from a previous run can never overwrite a newer result.
 */
export function useBacktest() {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  // `mounted` is reset to true inside the effect so React 18 StrictMode's
  // mount -> cleanup -> remount cycle cannot leave it stuck at false.
  const mounted = useRef(true);
  const runSeq = useRef(0);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const execute = useCallback(
    async (request: () => Promise<{ data: BacktestResult }>): Promise<boolean> => {
      const seq = ++runSeq.current;
      setLoading(true);
      setError(null);
      setResult(null);
      try {
        const res = await request();
        if (!mounted.current || seq !== runSeq.current) return false;
        setResult(res.data);
        setLoading(false);
        return true;
      } catch (err) {
        if (mounted.current && seq === runSeq.current) {
          setError(errorDetail(err) || 'Backtest failed');
          setLoading(false);
        }
        return false;
      }
    },
    [],
  );

  const runAdvanced = useCallback(
    (payload: AdvancedBacktestRequest) => execute(() => apiHelpers.runAdvancedBacktest(payload)),
    [execute],
  );

  const runWalkForward = useCallback(
    (payload: WalkForwardRequest) => execute(() => apiHelpers.runWalkForward(payload)),
    [execute],
  );

  const clear = useCallback(() => {
    runSeq.current += 1;
    setResult(null);
    setError(null);
    setLoading(false);
  }, []);

  return { runAdvanced, runWalkForward, loading, result, error, clear };
}

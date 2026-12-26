import { useMarketStore } from '../stores/marketStore';
import { useEffect } from 'react';

export function useMarketData(symbols: string[]) {
  const { quotes, fetchQuote } = useMarketStore();

  useEffect(() => {
    symbols.forEach(s => fetchQuote(s));
  }, [symbols.join(',')]);

  return symbols.map(s => ({
    symbol: s,
    data: quotes[s],
  }));
}
import { Card } from '../ui/Card';

interface OrderBookProps {
  bids: [number, number][];
  asks: [number, number][];
}

export default function OrderBook({ bids = [], asks = [] }: OrderBookProps) {
  const maxTotal = Math.max(
    bids.reduce((acc, [, qty]) => acc + qty, 0),
    asks.reduce((acc, [, qty]) => acc + qty, 0)
  ) || 1;

  return (
    <Card title="Order Book">
      <div className="grid grid-cols-2 gap-4 text-sm">
        <div>
          <div className="text-xs text-gray-400 mb-1">Bids</div>
          {bids.slice(0, 10).map(([price, qty], i) => (
            <div
              key={i}
              className="flex justify-between py-0.5 relative"
            >
              <span className="text-accent font-mono">{price.toFixed(2)}</span>
              <span className="text-gray-400 font-mono">{qty.toFixed(2)}</span>
              <div
                className="absolute right-0 top-0 h-full bg-accent/10 rounded"
                style={{ width: `${(qty / maxTotal) * 100}%` }}
              />
            </div>
          ))}
        </div>
        <div>
          <div className="text-xs text-gray-400 mb-1">Asks</div>
          {asks.slice(0, 10).map(([price, qty], i) => (
            <div
              key={i}
              className="flex justify-between py-0.5 relative"
            >
              <span className="text-danger font-mono">{price.toFixed(2)}</span>
              <span className="text-gray-400 font-mono">{qty.toFixed(2)}</span>
              <div
                className="absolute right-0 top-0 h-full bg-danger/10 rounded"
                style={{ width: `${(qty / maxTotal) * 100}%` }}
              />
            </div>
          ))}
        </div>
      </div>
    </Card>
  );
}
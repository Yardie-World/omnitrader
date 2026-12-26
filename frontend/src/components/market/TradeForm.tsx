import { useState, useEffect } from 'react';
import { Input } from '../ui/Input';
import { Button } from '../ui/Button';

interface TradeFormProps {
  symbol: string;
  currentPrice: number;
  onSubmit: (side: 'buy' | 'sell', quantity: number, price: number) => void;
}

export default function TradeForm({ symbol, currentPrice, onSubmit }: TradeFormProps) {
  const [side, setSide] = useState<'buy' | 'sell'>('buy');
  const [quantity, setQuantity] = useState(1);
  const [price, setPrice] = useState(currentPrice);

  // Keep the limit price in sync when the symbol/price changes.
  useEffect(() => {
    setPrice(currentPrice);
  }, [currentPrice]);

  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <Button
          variant={side === 'buy' ? 'primary' : 'secondary'}
          className="flex-1"
          onClick={() => setSide('buy')}
        >
          Buy
        </Button>
        <Button
          variant={side === 'sell' ? 'danger' : 'secondary'}
          className="flex-1"
          onClick={() => setSide('sell')}
        >
          Sell
        </Button>
      </div>

      <div className="text-sm text-gray-400">
        {symbol} @ ${currentPrice.toFixed(2)}
      </div>

      <Input
        type="number"
        label="Quantity"
        value={quantity}
        onChange={(e) => setQuantity(parseFloat(e.target.value))}
        min={0.01}
        step={0.01}
      />

      <Input
        type="number"
        label="Limit Price"
        value={price}
        onChange={(e) => setPrice(parseFloat(e.target.value))}
        step={0.01}
      />

      <div className="text-xs text-gray-400">
        Estimated: ${(quantity * price).toFixed(2)}
      </div>

      <Button
        variant={side === 'buy' ? 'primary' : 'danger'}
        className="w-full"
        onClick={() => onSubmit(side, quantity, price)}
      >
        {side === 'buy' ? 'Buy' : 'Sell'} {symbol}
      </Button>
    </div>
  );
}
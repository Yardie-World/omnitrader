import { useState } from 'react';
import { Search } from 'lucide-react';
import { Input } from '../ui/Input';
import { Badge } from '../ui/Badge';

interface Asset {
  symbol: string;
  name: string;
  price: number;
  change: number;
  changePct: number;
}

interface AssetListProps {
  assets: Asset[];
  onSelect?: (symbol: string) => void;
}

export default function AssetList({ assets = [], onSelect }: AssetListProps) {
  const [search, setSearch] = useState('');

  const filtered = assets.filter(a =>
    a.symbol.toLowerCase().includes(search.toLowerCase()) ||
    a.name.toLowerCase().includes(search.toLowerCase())
  );

  return (
    <div>
      <div className="mb-3">
        <Input
          placeholder="Search assets..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          icon={<Search size={16} />}
        />
      </div>
      <div className="space-y-1">
        {filtered.map((asset) => (
          <div
            key={asset.symbol}
            className="flex items-center justify-between p-2 rounded-lg hover:bg-elevated cursor-pointer transition"
            onClick={() => onSelect?.(asset.symbol)}
          >
            <div>
              <div className="font-semibold text-sm">{asset.symbol}</div>
              <div className="text-xs text-gray-400">{asset.name}</div>
            </div>
            <div className="text-right">
              <div className="font-mono text-sm">${asset.price.toFixed(2)}</div>
              <Badge variant={asset.change >= 0 ? 'success' : 'danger'}>
                {asset.change >= 0 ? '+' : ''}{asset.changePct.toFixed(2)}%
              </Badge>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
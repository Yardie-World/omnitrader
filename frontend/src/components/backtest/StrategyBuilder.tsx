import { useState } from 'react';
import { Card } from '../ui/Card';
import { Input } from '../ui/Input';
import { Select } from '../ui/Select';
import { Button } from '../ui/Button';
import { Plus, X } from 'lucide-react';

interface Condition {
  id: string;
  indicator: string;
  operator: string;
  value: string;
}

export default function StrategyBuilder() {
  const [conditions, setConditions] = useState<Condition[]>([
    { id: '1', indicator: 'SMA', operator: '>', value: '50' }
  ]);

  const addCondition = () => {
    setConditions([...conditions, {
      id: String(Date.now()),
      indicator: 'SMA',
      operator: '>',
      value: ''
    }]);
  };

  const removeCondition = (id: string) => {
    setConditions(conditions.filter(c => c.id !== id));
  };

  return (
    <Card title="Strategy Builder">
      <div className="space-y-4">
        <div>
          <label className="text-xs text-gray-400 block mb-1">Strategy Name</label>
          <Input placeholder="My Strategy" />
        </div>

        <div>
          <label className="text-xs text-gray-400 block mb-2">Conditions</label>
          {conditions.map((cond, index) => (
            <div key={cond.id} className="flex gap-2 items-center mb-2">
              <span className="text-xs text-gray-500 w-6">{index + 1}.</span>
              <Select
                value={cond.indicator}
                onChange={(e) => setConditions(conditions.map(c =>
                  c.id === cond.id ? { ...c, indicator: e.target.value } : c
                ))}
                className="flex-1"
              >
                <option value="SMA">SMA</option>
                <option value="EMA">EMA</option>
                <option value="RSI">RSI</option>
                <option value="MACD">MACD</option>
                <option value="BB">Bollinger Bands</option>
              </Select>
              <Select
                value={cond.operator}
                onChange={(e) => setConditions(conditions.map(c =>
                  c.id === cond.id ? { ...c, operator: e.target.value } : c
                ))}
                className="w-24"
              >
                <option value=">">&gt;</option>
                <option value="<">&lt;</option>
                <option value=">=">&gt;=</option>
                <option value="<=">&lt;=</option>
                <option value="==">=</option>
              </Select>
              <Input
                value={cond.value}
                onChange={(e) => setConditions(conditions.map(c =>
                  c.id === cond.id ? { ...c, value: e.target.value } : c
                ))}
                placeholder="Value"
                className="w-24"
              />
              <button
                onClick={() => removeCondition(cond.id)}
                className="p-1 rounded hover:bg-elevated text-gray-400"
              >
                <X size={16} />
              </button>
            </div>
          ))}
          <Button size="sm" variant="ghost" onClick={addCondition}>
            <Plus size={14} className="mr-1" /> Add Condition
          </Button>
        </div>

        <div>
          <label className="text-xs text-gray-400 block mb-1">Action</label>
          <Select>
            <option value="buy">BUY</option>
            <option value="sell">SELL</option>
            <option value="hold">HOLD</option>
          </Select>
        </div>

        <Button className="w-full">Generate Strategy Code</Button>
      </div>
    </Card>
  );
}
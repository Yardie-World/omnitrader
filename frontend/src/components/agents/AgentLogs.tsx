import { useEffect, useRef } from 'react';
import { Card } from '../ui/Card';
import { Button } from '../ui/Button';
import { Download } from 'lucide-react';

interface AgentLogsProps {
  logs: string[];
  onClear?: () => void;
}

export default function AgentLogs({ logs = [], onClear }: AgentLogsProps) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (containerRef.current) {
      containerRef.current.scrollTop = containerRef.current.scrollHeight;
    }
  }, [logs]);

  return (
    <Card title="Agent Logs">
      <div className="flex justify-end gap-2 mb-2">
        {onClear && (
          <Button size="sm" variant="ghost" onClick={onClear}>
            Clear
          </Button>
        )}
        <Button size="sm" variant="ghost">
          <Download size={14} className="mr-1" /> Export
        </Button>
      </div>
      <div
        ref={containerRef}
        className="bg-base rounded-lg p-3 h-64 overflow-y-auto font-mono text-xs"
      >
        {logs.map((log, i) => (
          <div key={i} className="text-gray-400 border-b border-border/20 py-0.5">
            <span className="text-gray-600">$</span> {log}
          </div>
        ))}
        {logs.length === 0 && (
          <div className="text-gray-500 h-full flex items-center justify-center">
            No logs yet
          </div>
        )}
      </div>
    </Card>
  );
}
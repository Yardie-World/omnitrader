import { useEffect, useState } from 'react';
import { X, CheckCircle, AlertCircle, Info } from 'lucide-react';
import { cn } from '../../lib/utils';

interface ToastProps {
  message: string;
  type?: 'success' | 'error' | 'info';
  duration?: number;
  onClose: () => void;
}

export function Toast({ message, type = 'info', duration = 4000, onClose }: ToastProps) {
  const [visible, setVisible] = useState(true);

  useEffect(() => {
    const timer = setTimeout(() => {
      setVisible(false);
      setTimeout(onClose, 300);
    }, duration);
    return () => clearTimeout(timer);
  }, [duration, onClose]);

  const icons = {
    success: <CheckCircle size={20} className="text-accent" />,
    error: <AlertCircle size={20} className="text-danger" />,
    info: <Info size={20} className="text-info" />,
  };

  return (
    <div
      className={cn(
        'flex items-center gap-3 bg-surface border border-border rounded-xl px-4 py-3 shadow-lg transition-all duration-300 min-w-[300px]',
        visible ? 'opacity-100 translate-y-0' : 'opacity-0 -translate-y-4'
      )}
    >
      {icons[type]}
      <span className="flex-1 text-sm">{message}</span>
      <button onClick={onClose} className="text-gray-400 hover:text-gray-100 transition">
        <X size={16} />
      </button>
    </div>
  );
}
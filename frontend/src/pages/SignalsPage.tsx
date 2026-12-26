import SignalScanner from '../components/signals/SignalScanner';
import PrecisionCard from '../components/signals/PrecisionCard';

export default function SignalsPage() {
  return (
    <div className="space-y-4">
      <SignalScanner />
      <PrecisionCard />
    </div>
  );
}

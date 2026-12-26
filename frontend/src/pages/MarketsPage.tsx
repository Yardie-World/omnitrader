import { useParams } from 'react-router-dom';
import MarketScanner from '../components/market/MarketScanner';

export default function MarketsPage() {
  const { assetClass } = useParams<{ assetClass: string }>();
  return <MarketScanner assetClass={assetClass || 'stock'} />;
}
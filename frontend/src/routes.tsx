import { Routes, Route } from 'react-router-dom';
import DashboardPage from './pages/DashboardPage';
import ChartPage from './pages/ChartPage';
import ExtensionMirrorPage from './pages/ExtensionMirrorPage';
import MarketsPage from './pages/MarketsPage';
import AgentsPage from './pages/AgentsPage';
import CommunityPage from './pages/CommunityPage';
import BacktestPage from './pages/BacktestPage';
import SignalsPage from './pages/SignalsPage';
import ExecutionPage from './pages/ExecutionPage';
import SentimentPage from './pages/SentimentPage';
import WorldNewsPage from './pages/WorldNewsPage';
import PortfolioPage from './pages/PortfolioPage';
import SettingsPage from './pages/SettingsPage';
import Login from './pages/Login';
import Register from './pages/Register';
import NotFound from './pages/NotFound';

export const AppRoutes = () => {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
      <Route path="/" element={<DashboardPage />} />
      <Route path="/chart" element={<ChartPage />} />
      <Route path="/mirror" element={<ExtensionMirrorPage />} />
      <Route path="/markets" element={<MarketsPage />} />
      <Route path="/markets/:assetClass" element={<MarketsPage />} />
      <Route path="/agents" element={<AgentsPage />} />
      <Route path="/community" element={<CommunityPage />} />
      <Route path="/signals" element={<SignalsPage />} />
      <Route path="/execution" element={<ExecutionPage />} />
      <Route path="/backtest" element={<BacktestPage />} />
      <Route path="/sentiment" element={<SentimentPage />} />
      <Route path="/world-news" element={<WorldNewsPage />} />
      <Route path="/portfolio" element={<PortfolioPage />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
};
import { QueryClient, QueryClientProvider } from 'react-query';
import { Toaster } from 'react-hot-toast';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { useEffect } from 'react';
import { useAuthStore } from './stores/authStore';

import ErrorBoundary from './components/ErrorBoundary';
import Layout from './components/layout/Layout';
import DashboardPage from './pages/DashboardPage';
import DeskPage from './pages/DeskPage';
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

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      // Never retry client errors (401/403/404/422): retrying only adds
      // delay and login/alert toasts would fire repeatedly. Transient
      // network/5xx errors get two quick retries.
      retry: (failureCount, error: unknown) => {
        const status = (error as { response?: { status?: number } })?.response?.status;
        if (typeof status === 'number' && status >= 400 && status < 500) return false;
        return failureCount < 2;
      },
      staleTime: 30000,
    },
  },
});

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { isAuthenticated } = useAuthStore();
  if (!isAuthenticated) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

function App() {
  const { checkAuth } = useAuthStore();

  useEffect(() => {
    checkAuth();
  }, []);

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <ErrorBoundary>
        <Toaster
          position="top-right"
          toastOptions={{
            duration: 4000,
            style: {
              background: 'rgb(var(--color-elevated) / 0.92)',
              color: 'rgb(var(--gray-100))',
              border: '1px solid rgb(var(--color-accent) / 0.3)',
              borderRadius: '14px',
              boxShadow:
                '0 18px 40px -18px rgba(0,0,0,0.7), 0 0 26px -12px rgb(var(--color-accent) / 0.6)',
              backdropFilter: 'blur(14px)',
            },
            success: {
              iconTheme: { primary: 'rgb(var(--color-accent))', secondary: 'rgb(var(--color-base))' },
            },
            error: {
              iconTheme: { primary: 'rgb(var(--color-danger))', secondary: 'rgb(var(--color-base))' },
            },
          }}
        />
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />
          <Route
            path="/*"
            element={
              <ProtectedRoute>
                <Layout>
                  <Routes>
                    <Route path="/" element={<DashboardPage />} />
                    <Route path="/desk" element={<DeskPage />} />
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
                </Layout>
              </ProtectedRoute>
            }
          />
        </Routes>
        </ErrorBoundary>
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
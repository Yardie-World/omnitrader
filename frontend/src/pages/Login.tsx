import { useState } from 'react';
import { useAuthStore } from '../stores/authStore';
import { useNavigate, Link } from 'react-router-dom';
import { Input } from '../components/ui/Input';
import { Button } from '../components/ui/Button';
import AuthShell from '../components/layout/AuthShell';
import { errorDetail } from '../hooks/useLLMProviders';
import toast from 'react-hot-toast';

export default function Login() {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const { login, loading } = useAuthStore();
  const navigate = useNavigate();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password) {
      toast.error('Username and password are required');
      return;
    }
    try {
      await login(username.trim(), password);
      toast.success('Welcome back');
      navigate('/');
    } catch (err: unknown) {
      toast.error(errorDetail(err) || 'Login failed. Check your credentials.');
    }
  };

  return (
    <AuthShell
      title="Welcome back"
      subtitle="Sign in to your account. New accounts start in Demo mode."
      footer={
        <>
          Don&apos;t have an account?{' '}
          <Link to="/register" className="font-semibold text-accent hover:underline">
            Register
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <Input
          type="text"
          placeholder="Username"
          aria-label="Username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoComplete="username"
          required
        />
        <Input
          type="password"
          placeholder="Password"
          aria-label="Password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          required
        />
        <Button type="submit" className="w-full" loading={loading}>
          Login
        </Button>
      </form>
    </AuthShell>
  );
}

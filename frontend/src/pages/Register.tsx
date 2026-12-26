import { useState } from 'react';
import { useAuthStore } from '../stores/authStore';
import { useNavigate, Link } from 'react-router-dom';
import { Input } from '../components/ui/Input';
import { Button } from '../components/ui/Button';
import AuthShell from '../components/layout/AuthShell';
import { errorDetail } from '../hooks/useLLMProviders';
import toast from 'react-hot-toast';

export default function Register() {
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const { register, loading } = useAuthStore();
  const navigate = useNavigate();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !email.trim() || !password) {
      toast.error('All fields are required');
      return;
    }
    if (password.length < 10) {
      toast.error('Password must be at least 10 characters');
      return;
    }
    if (!/[A-Za-z]/.test(password) || !/[0-9]/.test(password)) {
      toast.error('Password must contain a letter and a number');
      return;
    }
    try {
      await register(username.trim(), email.trim(), password);
      toast.success('Registration successful! Please login.');
      navigate('/login');
    } catch (err: unknown) {
      toast.error(errorDetail(err) || 'Registration failed');
    }
  };

  return (
    <AuthShell
      title="Create account"
      subtitle="Create an account to start with a Demo paper trading account."
      footer={
        <>
          Already have an account?{' '}
          <Link to="/login" className="font-semibold text-accent hover:underline">
            Login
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
          type="email"
          placeholder="Email"
          aria-label="Email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          autoComplete="email"
          required
        />
        <Input
          type="password"
          placeholder="Password (min 10 chars, letter + number)"
          aria-label="Password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="new-password"
          required
        />
        <Button type="submit" className="w-full" loading={loading}>
          Register
        </Button>
      </form>
    </AuthShell>
  );
}

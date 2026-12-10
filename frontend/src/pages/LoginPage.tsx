import React, { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../services/api';
import { AuthLayout, buttonClass, inputClass } from './AuthLayout';

const REASONS: Record<string, string> = {
  session_replaced: 'You signed in on another device, so you were signed out here.',
  expired: 'Your session ended. Please sign in again.',
};

export const LoginPage: React.FC = () => {
  const { login, reason } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const from = (location.state as { from?: string } | null)?.from || '/';

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await login(username.trim(), password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(errorMessage(err, 'Could not sign in. Please try again.'));
    } finally {
      setBusy(false);
    }
  };

  const notice = reason ? REASONS[reason] : undefined;

  return (
    <AuthLayout title="Sign in to your vault">
      {notice && (
        <div role="status" className="mb-4 rounded bg-amber-50 p-3 text-sm text-amber-900">
          {notice}
        </div>
      )}
      <form className="space-y-5" onSubmit={submit} noValidate>
        <div>
          <label htmlFor="username" className="block text-sm font-medium text-gray-700">
            Username
          </label>
          <input
            id="username"
            name="username"
            autoComplete="username"
            required
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            className={inputClass}
          />
        </div>
        <div>
          <label htmlFor="password" className="block text-sm font-medium text-gray-700">
            Password
          </label>
          <input
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={inputClass}
          />
        </div>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy || !username || !password} className={buttonClass}>
          {busy ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
      <p className="mt-6 text-center text-sm text-gray-600">
        No account?{' '}
        <Link to="/signup" className="font-medium text-primary-700 hover:text-primary-800">
          Create one
        </Link>
      </p>
    </AuthLayout>
  );
};

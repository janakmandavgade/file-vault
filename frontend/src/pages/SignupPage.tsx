import React, { useState } from 'react';
import axios from 'axios';
import { Link, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../services/api';
import { AuthLayout, buttonClass, inputClass } from './AuthLayout';

const USERNAME_RE = /^[A-Za-z0-9_.-]{3,32}$/;

type FieldErrors = { username?: string; password?: string; confirm?: string };

export const SignupPage: React.FC = () => {
  const { signup } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const validate = (): FieldErrors => {
    const errors: FieldErrors = {};
    if (!USERNAME_RE.test(username.trim())) {
      errors.username = 'Use 3-32 characters: letters, digits, dot, dash or underscore.';
    }
    if (password.length < 8) errors.password = 'Use at least 8 characters.';
    if (confirm !== password) errors.confirm = 'Passwords do not match.';
    return errors;
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    const errors = validate();
    setFieldErrors(errors);
    if (Object.keys(errors).length) return;
    setBusy(true);
    try {
      await signup(username.trim(), password);
      navigate('/', { replace: true });
    } catch (err) {
      const data = axios.isAxiosError(err) ? (err.response?.data as Record<string, string[]> | undefined) : undefined;
      if (data && (data.username || data.password)) {
        setFieldErrors({ username: data.username?.[0], password: data.password?.join(' ') });
      } else {
        setError(errorMessage(err, 'Could not create the account. Please try again.'));
      }
    } finally {
      setBusy(false);
    }
  };

  const field = (
    id: keyof FieldErrors,
    label: string,
    value: string,
    set: (v: string) => void,
    type = 'text',
    autoComplete = 'off',
  ) => (
    <div>
      <label htmlFor={id} className="block text-sm font-medium text-gray-700">
        {label}
      </label>
      <input
        id={id}
        name={id}
        type={type}
        autoComplete={autoComplete}
        value={value}
        onChange={(e) => set(e.target.value)}
        aria-invalid={!!fieldErrors[id]}
        aria-describedby={fieldErrors[id] ? `${id}-error` : undefined}
        className={inputClass}
      />
      {fieldErrors[id] && (
        <p id={`${id}-error`} className="mt-1 text-xs text-red-600">
          {fieldErrors[id]}
        </p>
      )}
    </div>
  );

  return (
    <AuthLayout title="Create your vault">
      <form className="space-y-5" onSubmit={submit} noValidate>
        {field('username', 'Username', username, setUsername, 'text', 'username')}
        {field('password', 'Password', password, setPassword, 'password', 'new-password')}
        {field('confirm', 'Confirm password', confirm, setConfirm, 'password', 'new-password')}
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy} className={buttonClass}>
          {busy ? 'Creating account…' : 'Create account'}
        </button>
      </form>
      <p className="mt-6 text-center text-sm text-gray-600">
        Already have an account?{' '}
        <Link to="/login" className="font-medium text-primary-700 hover:text-primary-800">
          Sign in
        </Link>
      </p>
    </AuthLayout>
  );
};

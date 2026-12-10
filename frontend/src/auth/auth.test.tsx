import React from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClientProvider } from '@tanstack/react-query';
import { authService } from '../services/authService';
import { handleResponseError } from '../services/api';
import { LoginPage } from '../pages/LoginPage';
import { SignupPage } from '../pages/SignupPage';
import { httpError, makeClient, makeMe } from '../test/utils';
import { AuthProvider, useAuth } from './AuthContext';
import { GuestOnlyRoute, ProtectedRoute } from './ProtectedRoute';

jest.mock('../services/authService', () => ({
  authService: { me: jest.fn(), primeCsrf: jest.fn(), login: jest.fn(), signup: jest.fn(), logout: jest.fn() },
}));
const auth = authService as jest.Mocked<typeof authService>;

const Home = () => {
  const { user, logout } = useAuth();
  return (
    <div>
      <p>home of {user?.username}</p>
      <button onClick={() => logout()}>sign out</button>
    </div>
  );
};

const renderApp = (route: string) => {
  const client = makeClient();
  const utils = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<GuestOnlyRoute><LoginPage /></GuestOnlyRoute>} />
            <Route path="/signup" element={<GuestOnlyRoute><SignupPage /></GuestOnlyRoute>} />
            <Route path="/" element={<ProtectedRoute><Home /></ProtectedRoute>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { client, ...utils };
};

beforeEach(() => {
  jest.resetAllMocks();
  auth.primeCsrf.mockResolvedValue();
});

describe('routing guards', () => {
  it('sends signed-out users to the login page', async () => {
    auth.me.mockRejectedValue(httpError(401, {}, '/auth/me/'));
    renderApp('/');
    expect(await screen.findByRole('heading', { name: 'Sign in to your vault' })).toBeInTheDocument();
  });

  it('shows the vault to signed-in users and keeps them off /login', async () => {
    auth.me.mockResolvedValue(makeMe());
    renderApp('/login');
    expect(await screen.findByText('home of alice')).toBeInTheDocument();
  });
});

describe('LoginPage', () => {
  beforeEach(() => auth.me.mockRejectedValue(httpError(401, {}, '/auth/me/')));

  it('signs in and opens the vault', async () => {
    auth.login.mockResolvedValue(makeMe({ username: 'bob' }));
    renderApp('/login');
    await userEvent.type(await screen.findByLabelText('Username'), ' bob ');
    await userEvent.type(screen.getByLabelText('Password'), 'secret-pass');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('home of bob')).toBeInTheDocument();
    expect(auth.primeCsrf).toHaveBeenCalled();
    expect(auth.login).toHaveBeenCalledWith('bob', 'secret-pass');
  });

  it('shows the server error', async () => {
    auth.login.mockRejectedValue(httpError(400, { detail: 'Wrong username or password.' }));
    renderApp('/login');
    await userEvent.type(await screen.findByLabelText('Username'), 'bob');
    await userEvent.type(screen.getByLabelText('Password'), 'nope-nope');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong username or password.');
  });

  it('explains a session replaced by a login elsewhere', async () => {
    auth.me.mockResolvedValueOnce(makeMe());
    renderApp('/');
    expect(await screen.findByText('home of alice')).toBeInTheDocument();
    // An API call now answers 401 session_replaced.
    await act(async () => {
      await handleResponseError(httpError(401, { code: 'session_replaced' }, '/files/')).catch(() => undefined);
    });
    expect(await screen.findByRole('status')).toHaveTextContent('You signed in on another device');
  });

  it('clears cached data on sign-out', async () => {
    auth.me.mockResolvedValueOnce(makeMe());
    auth.logout.mockResolvedValue();
    const { client } = renderApp('/');
    client.setQueryData(['files'], { secret: true });
    await userEvent.click(await screen.findByRole('button', { name: 'sign out' }));
    await waitFor(() => expect(client.getQueryData(['files'])).toBeUndefined());
    expect(await screen.findByRole('heading', { name: 'Sign in to your vault' })).toBeInTheDocument();
  });
});

describe('SignupPage', () => {
  beforeEach(() => auth.me.mockRejectedValue(httpError(401, {}, '/auth/me/')));

  const fill = async (username: string, password: string, confirm = password) => {
    await userEvent.type(await screen.findByLabelText('Username'), username);
    await userEvent.type(screen.getByLabelText('Password'), password);
    await userEvent.type(screen.getByLabelText('Confirm password'), confirm);
    await userEvent.click(screen.getByRole('button', { name: 'Create account' }));
  };

  it('validates before calling the server', async () => {
    renderApp('/signup');
    await fill('a b', 'short', 'other');
    expect(screen.getByText(/Use 3-32 characters/)).toBeInTheDocument();
    expect(screen.getByText('Use at least 8 characters.')).toBeInTheDocument();
    expect(screen.getByText('Passwords do not match.')).toBeInTheDocument();
    expect(auth.signup).not.toHaveBeenCalled();
  });

  it('creates the account and opens the vault', async () => {
    auth.signup.mockResolvedValue(makeMe({ username: 'carol' }));
    renderApp('/signup');
    await fill('carol', 'long-enough-pass');
    expect(await screen.findByText('home of carol')).toBeInTheDocument();
  });

  it('shows server field errors', async () => {
    auth.signup.mockRejectedValue(httpError(400, { username: ['That username is taken.'] }));
    renderApp('/signup');
    await fill('carol', 'long-enough-pass');
    expect(await screen.findByText('That username is taken.')).toBeInTheDocument();
  });
});

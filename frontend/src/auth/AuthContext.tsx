import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import axios from 'axios';
import { setUnauthorizedHandler } from '../services/api';
import { authService } from '../services/authService';
import { Me } from '../types/file';

export type SignedOutReason = 'session_replaced' | 'expired' | 'logged_out' | null;

interface AuthState {
  user: Me | null;
  loading: boolean;
  /** Why the user was last signed out, for the login page banner. */
  reason: SignedOutReason;
  login: (username: string, password: string) => Promise<Me>;
  signup: (username: string, password: string) => Promise<Me>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthState | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [reason, setReason] = useState<SignedOutReason>(null);

  const signOutLocally = useCallback(
    (why: SignedOutReason) => {
      setUser(null);
      setReason(why);
      // Never show one user's cached files to the next.
      queryClient.clear();
    },
    [queryClient],
  );

  useEffect(() => {
    setUnauthorizedHandler((code) => signOutLocally(code === 'session_replaced' ? 'session_replaced' : 'expired'));
    return () => setUnauthorizedHandler(null);
  }, [signOutLocally]);

  const refresh = useCallback(async () => {
    try {
      setUser(await authService.me());
    } catch (error) {
      if (axios.isAxiosError(error) && error.response?.status === 401) {
        const code = (error.response.data as { code?: string } | undefined)?.code;
        setUser(null);
        if (code === 'session_replaced') setReason('session_replaced');
      } else {
        throw error;
      }
    }
  }, []);

  useEffect(() => {
    refresh()
      .catch(() => setUser(null))
      .finally(() => setLoading(false));
  }, [refresh]);

  const login = useCallback(
    async (username: string, password: string) => {
      await authService.primeCsrf();
      const me = await authService.login(username, password);
      queryClient.clear();
      setUser(me);
      setReason(null);
      return me;
    },
    [queryClient],
  );

  const signup = useCallback(
    async (username: string, password: string) => {
      await authService.primeCsrf();
      const me = await authService.signup(username, password);
      queryClient.clear();
      setUser(me);
      setReason(null);
      return me;
    },
    [queryClient],
  );

  const logout = useCallback(async () => {
    try {
      await authService.logout();
    } finally {
      signOutLocally('logged_out');
    }
  }, [signOutLocally]);

  const value = useMemo(
    () => ({ user, loading, reason, login, signup, logout, refresh }),
    [user, loading, reason, login, signup, logout, refresh],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export const useAuth = (): AuthState => {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>');
  return ctx;
};

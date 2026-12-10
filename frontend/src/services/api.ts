import axios, { AxiosError } from 'axios';

// Same origin: Django serves both the SPA and /api (in development the CRA
// dev server proxies /api, see setupProxy.js).
export const API_URL = process.env.REACT_APP_API_URL || '/api';

export const api = axios.create({
  baseURL: API_URL,
  withCredentials: true,
  // Django's CSRF cookie and header; axios copies the cookie into the header
  // for same-origin requests.
  xsrfCookieName: 'csrftoken',
  xsrfHeaderName: 'X-CSRFToken',
});

type UnauthorizedHandler = (code: string | undefined) => void;
let onUnauthorized: UnauthorizedHandler | null = null;

/** AuthContext registers this to react to an expired or replaced session. */
export const setUnauthorizedHandler = (handler: UnauthorizedHandler | null) => {
  onUnauthorized = handler;
};

const AUTH_PATHS = ['/auth/me/', '/auth/login/', '/auth/signup/', '/auth/logout/'];

export const handleResponseError = (error: AxiosError<{ code?: string }>) => {
  const url = error.config?.url ?? '';
  if (error.response?.status === 401 && !AUTH_PATHS.some((p) => url.endsWith(p)) && onUnauthorized) {
    onUnauthorized(error.response.data?.code);
  }
  return Promise.reject(error);
};

api.interceptors.response.use((response) => response, handleResponseError);

/** The server's message for a failed request, if it sent one. */
export const errorMessage = (error: unknown, fallback: string): string => {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as Record<string, unknown> | undefined;
    if (data && typeof data === 'object') {
      if (typeof data.detail === 'string') return data.detail;
      for (const value of Object.values(data)) {
        if (Array.isArray(value) && typeof value[0] === 'string') return value[0];
      }
    }
    if (!error.response) return 'Network error. Check your connection and try again.';
  }
  return fallback;
};

export const isClientError = (error: unknown): boolean => {
  if (!axios.isAxiosError(error) || !error.response) return false;
  const status = error.response.status;
  return status >= 400 && status < 500 && status !== 408 && status !== 429;
};

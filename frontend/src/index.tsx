import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import './index.css';
import App from './App';
import { AuthProvider } from './auth/AuthContext';
import { isClientError } from './services/api';
import { REFRESH_INTERVAL_MS } from './services/fileService';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Other devices of the same user change files: refresh in the
      // background and when the tab regains focus (hidden tabs idle).
      staleTime: REFRESH_INTERVAL_MS,
      refetchInterval: REFRESH_INTERVAL_MS,
      refetchOnWindowFocus: true,
      // 4xx answers (401, 404, 400) won't change on retry.
      retry: (failureCount, error) => !isClientError(error) && failureCount < 3,
    },
  },
});

const root = ReactDOM.createRoot(document.getElementById('root') as HTMLElement);

root.render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);

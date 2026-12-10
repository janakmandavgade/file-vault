import React from 'react';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AxiosError, AxiosResponse } from 'axios';
import { Folder, Me, VaultFile } from '../types/file';

export const makeClient = () =>
  new QueryClient({
    defaultOptions: { queries: { retry: false, refetchInterval: false }, mutations: { retry: false } },
  });

// A fresh client per test: no shared cache, no retries, no polling.
export const renderWithClient = (ui: React.ReactElement, { route = '/' }: { route?: string } = {}) => {
  const client = makeClient();
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
      </QueryClientProvider>,
    ),
  };
};

export const makeFile = (overrides: Partial<VaultFile> = {}): VaultFile => ({
  id: 'file-1',
  name: 'report.pdf',
  folder: 'root',
  size: 2048,
  file_type: 'application/pdf',
  content_hash: 'a'.repeat(64),
  uploaded_at: '2026-10-29T10:00:00Z',
  updated_at: '2026-10-29T10:00:00Z',
  download_url: '/api/files/file-1/download/',
  ...overrides,
});

export const makeFolder = (overrides: Partial<Folder> = {}): Folder => ({
  id: 'folder-1',
  name: 'Docs',
  parent: 'root',
  created_at: '2026-10-29T10:00:00Z',
  ...overrides,
});

export const makeMe = (overrides: Partial<Me> = {}): Me => ({
  id: 1,
  username: 'alice',
  is_staff: false,
  used_bytes: 0,
  quota_bytes: 5 * 1024 ** 3,
  root_folder_id: 'root',
  limits: { chunk_size: 4, max_file_size: 1000 },
  ...overrides,
});

// An axios error with an HTTP response, as the API returns it.
export const httpError = (status: number, data: unknown = {}, url = '/x/') =>
  new AxiosError(`Request failed with status code ${status}`, String(status), { url } as AxiosResponse['config'], undefined, {
    status,
    data,
    statusText: '',
    headers: {},
    config: { url } as AxiosResponse['config'],
  } as AxiosResponse);

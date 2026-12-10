import React from 'react';
import { screen } from '@testing-library/react';
import { fileService } from '../services/fileService';
import { renderWithClient } from '../test/utils';
import { StorageStats } from './StorageStats';

jest.mock('../services/fileService', () => ({
  ...jest.requireActual('../services/fileService'),
  fileService: { getStats: jest.fn() },
}));
const svc = fileService as jest.Mocked<typeof fileService>;
const SAVINGS = {
  logical_bytes: 0, physical_bytes: 0, unique_chunks: 0, saved_bytes: 0, savings_percent: 0, duplicate_files: 0,
};

describe('StorageStats', () => {
  it('shows usage against the quota', async () => {
    svc.getStats.mockResolvedValue({ ...SAVINGS, file_count: 3, folder_count: 1, used_bytes: 1024 * 1024, quota_bytes: 4 * 1024 * 1024 });
    renderWithClient(<StorageStats />);
    expect(await screen.findByTestId('quota-text')).toHaveTextContent('1.00 MB of 4.00 MB used');
    expect(screen.getByRole('progressbar', { name: 'Storage used' })).toHaveAttribute('aria-valuenow', '25');
    expect(screen.getByText(/3 files · 1 folder/)).toBeInTheDocument();
    expect(screen.queryByTestId('global-stats')).not.toBeInTheDocument();
  });

  it('shows global dedup savings to staff', async () => {
    svc.getStats.mockResolvedValue({
      ...SAVINGS,
      file_count: 1, folder_count: 0, used_bytes: 10, quota_bytes: 100,
      global: { logical_bytes: 2048, unique_chunks: 1, physical_bytes: 1024, saved_bytes: 1024, savings_percent: 50 },
    });
    renderWithClient(<StorageStats />);
    expect(await screen.findByTestId('global-stats')).toHaveTextContent('1.00 KB saved (50%)');
  });

  it('shows the user\'s own dedup savings', async () => {
    svc.getStats.mockResolvedValue({
      file_count: 3, folder_count: 0, used_bytes: 3072, quota_bytes: 10240,
      logical_bytes: 3072, physical_bytes: 1024, unique_chunks: 1, saved_bytes: 2048, savings_percent: 66.67,
      duplicate_files: 2,
    });
    renderWithClient(<StorageStats />);
    const savings = await screen.findByTestId('savings-stats');
    expect(savings).toHaveTextContent('Saved2.00 KB66.67% of uploaded data');
    expect(savings).toHaveTextContent('Stored on disk1.00 KB1 unique chunk');
    expect(savings).toHaveTextContent('Total uploaded3.00 KB3 files');
    expect(savings).toHaveTextContent('Duplicates2stored as references');
  });

  it('reports a load error', async () => {
    svc.getStats.mockRejectedValue(new Error('down'));
    renderWithClient(<StorageStats />);
    expect(await screen.findByText('Failed to load storage stats.')).toBeInTheDocument();
  });
});

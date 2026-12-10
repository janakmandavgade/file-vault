import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChartBarIcon } from '@heroicons/react/24/outline';
import { fileService } from '../services/fileService';
import { formatBytes } from '../utils/format';

const Stat: React.FC<{ label: string; value: string; hint?: string; highlight?: boolean }> = ({
  label,
  value,
  hint,
  highlight,
}) => (
  <div className="rounded-md border border-gray-200 p-3 min-w-0">
    <p className="text-xs font-medium uppercase tracking-wide text-gray-500">{label}</p>
    <p className={`mt-1 text-xl font-semibold truncate ${highlight ? 'text-green-700' : 'text-gray-900'}`}>{value}</p>
    {hint && <p className="mt-1 text-xs text-gray-500">{hint}</p>}
  </div>
);

const STAT_LABELS = ['Saved', 'Stored on disk', 'Total uploaded', 'Duplicates'];

export const StorageStats: React.FC = () => {
  const { data: stats, isLoading, error } = useQuery({ queryKey: ['file-stats'], queryFn: fileService.getStats });
  const usedPercent = stats && stats.quota_bytes ? Math.min(100, (stats.used_bytes / stats.quota_bytes) * 100) : 0;

  return (
    <div className="p-6">
      <div className="flex items-center mb-4">
        <ChartBarIcon className="h-6 w-6 text-primary-600 mr-2" />
        <h2 className="text-xl font-semibold text-gray-900">Storage</h2>
      </div>
      {error && <p className="text-sm text-red-600">Failed to load storage stats.</p>}
      {isLoading && (
        <div className="grid grid-cols-2 gap-3 animate-pulse" aria-busy="true">
          {STAT_LABELS.map((label) => (
            <Stat key={label} label={label} value="—" hint="Loading…" />
          ))}
        </div>
      )}
      {stats && (
        <>
          <p className="text-sm text-gray-700" data-testid="quota-text">
            {formatBytes(stats.used_bytes)} of {formatBytes(stats.quota_bytes)} used
          </p>
          <div
            className="mt-2 h-2 w-full rounded bg-gray-200"
            role="progressbar"
            aria-label="Storage used"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(usedPercent)}
          >
            <div
              className={`h-2 rounded ${usedPercent > 90 ? 'bg-red-500' : 'bg-primary-600'}`}
              style={{ width: `${usedPercent}%` }}
            />
          </div>
          <p className="mt-2 text-xs text-gray-500">
            {stats.file_count} {stats.file_count === 1 ? 'file' : 'files'} · {stats.folder_count}{' '}
            {stats.folder_count === 1 ? 'folder' : 'folders'}
          </p>

          <h3 className="mt-5 mb-2 text-sm font-semibold text-gray-900">Storage savings</h3>
          <div className="grid grid-cols-2 gap-3" data-testid="savings-stats">
            <Stat
              label="Saved"
              value={formatBytes(stats.saved_bytes)}
              hint={`${stats.savings_percent}% of uploaded data`}
              highlight={stats.saved_bytes > 0}
            />
            <Stat
              label="Stored on disk"
              value={formatBytes(stats.physical_bytes)}
              hint={`${stats.unique_chunks} unique ${stats.unique_chunks === 1 ? 'chunk' : 'chunks'}`}
            />
            <Stat
              label="Total uploaded"
              value={formatBytes(stats.logical_bytes)}
              hint={`${stats.file_count} ${stats.file_count === 1 ? 'file' : 'files'}`}
            />
            <Stat label="Duplicates" value={String(stats.duplicate_files)} hint="stored as references" />
          </div>

          {stats.global && (
            <div className="mt-4 rounded border border-green-200 bg-green-50 p-3 text-sm" data-testid="global-stats">
              <p className="font-medium text-green-900">Deduplication (all users)</p>
              <p className="text-green-800">
                {formatBytes(stats.global.saved_bytes)} saved ({stats.global.savings_percent}%) ·{' '}
                {formatBytes(stats.global.physical_bytes)} stored in {stats.global.unique_chunks} unique chunks for{' '}
                {formatBytes(stats.global.logical_bytes)} of files
              </p>
            </div>
          )}
        </>
      )}
    </div>
  );
};

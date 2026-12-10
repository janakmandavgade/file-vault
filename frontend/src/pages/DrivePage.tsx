import React, { useCallback, useState } from 'react';
import { useParams } from 'react-router-dom';
import { ArrowRightOnRectangleIcon } from '@heroicons/react/24/outline';
import { useAuth } from '../auth/AuthContext';
import { FileBrowser } from '../components/FileBrowser';
import { Footer } from '../components/Footer';
import { SearchFilters } from '../components/SearchFilters';
import { StorageStats } from '../components/StorageStats';
import { UploadPanel } from '../components/UploadPanel';
import { useDebounce } from '../hooks/useDebounce';
import { DEFAULT_FILTERS, FileFilters, Me } from '../types/file';
import { useUploads } from '../upload/useUploads';

export const DrivePage: React.FC = () => {
  const { user, logout } = useAuth();
  const me = user as Me; // ProtectedRoute guarantees a user
  const { folderId } = useParams();
  const currentFolder = folderId ?? me.root_folder_id;

  const [filters, setFilters] = useState<FileFilters>(DEFAULT_FILTERS);
  const [page, setPage] = useState(1);
  const debouncedFilters = useDebounce(filters, 300);
  const uploads = useUploads({
    username: me.username,
    chunkSize: me.limits.chunk_size,
    maxFileSize: me.limits.max_file_size,
  });

  const handleFiltersChange = (next: FileFilters) => {
    setFilters(next);
    setPage(1);
  };
  const onPageChange = useCallback((p: number) => setPage(p), []);

  return (
    <div className="min-h-screen bg-gray-100 flex flex-col">
      <header className="bg-white shadow">
        <div className="max-w-7xl mx-auto py-4 px-4 sm:px-6 lg:px-8 flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold text-gray-900">File Vault</h1>
            <p className="text-sm text-gray-500">Private, deduplicated file storage</p>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-sm text-gray-700" data-testid="current-user">
              {me.username}
            </span>
            <button
              onClick={() => logout()}
              className="inline-flex items-center rounded-md border border-gray-300 bg-white px-3 py-1.5 text-sm text-gray-700 hover:bg-gray-50"
            >
              <ArrowRightOnRectangleIcon className="h-4 w-4 mr-1" />
              Sign out
            </button>
          </div>
        </div>
      </header>
      <main className="w-full max-w-7xl mx-auto flex-1 py-6 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-3 px-4 sm:px-0">
          <div className="space-y-6 lg:col-span-1">
            <div className="bg-white shadow sm:rounded-lg">
              <UploadPanel
                items={uploads.items}
                maxFileSize={me.limits.max_file_size}
                onFiles={(files) => uploads.add(files, currentFolder)}
                onPause={uploads.pause}
                onResume={uploads.resume}
                onCancel={uploads.cancel}
                onClearFinished={uploads.clearFinished}
              />
            </div>
            <div className="bg-white shadow sm:rounded-lg">
              <StorageStats />
            </div>
          </div>
          <div className="space-y-6 lg:col-span-2">
            <div className="bg-white shadow sm:rounded-lg">
              <SearchFilters filters={filters} onChange={handleFiltersChange} />
            </div>
            <div className="bg-white shadow sm:rounded-lg">
              <FileBrowser
                folderId={currentFolder}
                rootFolderId={me.root_folder_id}
                filters={debouncedFilters}
                page={page}
                onPageChange={onPageChange}
              />
            </div>
          </div>
        </div>
      </main>
      <Footer />
    </div>
  );
};

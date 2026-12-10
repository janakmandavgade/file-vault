import React, { useEffect, useState } from 'react';
import { CloudArrowUpIcon, PauseIcon, PlayIcon, XMarkIcon } from '@heroicons/react/24/outline';
import { UploadItem } from '../upload/useUploads';
import { formatBytes } from '../utils/format';

interface UploadPanelProps {
  items: UploadItem[];
  maxFileSize: number;
  onFiles: (files: File[]) => void;
  onPause: (id: string) => void;
  onResume: (id: string) => void;
  onCancel: (id: string) => void;
  onClearFinished: () => void;
}

const STATUS_TEXT: Record<UploadItem['status'], string> = {
  queued: 'Waiting…',
  hashing: 'Preparing…',
  uploading: 'Uploading…',
  finishing: 'Finishing…',
  paused: 'Paused',
  done: 'Uploaded',
  error: 'Failed',
  cancelled: 'Cancelled',
};

const percent = (item: UploadItem) => (item.total ? Math.floor((item.done / item.total) * 100) : 100);

export const UploadPanel: React.FC<UploadPanelProps> = ({
  items,
  maxFileSize,
  onFiles,
  onPause,
  onResume,
  onCancel,
  onClearFinished,
}) => {
  const [dragActive, setDragActive] = useState(false);

  // Stray drops outside the zone must not navigate away from the app.
  useEffect(() => {
    const prevent = (e: DragEvent) => e.preventDefault();
    window.addEventListener('dragover', prevent);
    window.addEventListener('drop', prevent);
    return () => {
      window.removeEventListener('dragover', prevent);
      window.removeEventListener('drop', prevent);
    };
  }, []);

  const handleSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    if (files.length) onFiles(files);
    e.target.value = '';
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragActive(false);
    const files = Array.from(e.dataTransfer.files ?? []);
    if (files.length) onFiles(files);
  };

  const finished = items.some((i) => i.status === 'done' || i.status === 'cancelled');

  return (
    <div className="p-6">
      <div className="flex items-center mb-4">
        <CloudArrowUpIcon className="h-6 w-6 text-primary-600 mr-2" />
        <h2 className="text-xl font-semibold text-gray-900">Upload</h2>
      </div>
      <div
        aria-label="File drop zone"
        onDragOver={(e) => {
          e.preventDefault();
          setDragActive(true);
        }}
        onDragLeave={() => setDragActive(false)}
        onDrop={handleDrop}
        className={`flex justify-center px-6 pt-5 pb-6 border-2 border-dashed rounded-lg ${
          dragActive ? 'border-primary-500 bg-primary-50' : 'border-gray-300'
        }`}
      >
        <div className="space-y-1 text-center">
          <CloudArrowUpIcon className="mx-auto h-10 w-10 text-gray-400" />
          <div className="flex text-sm text-gray-600 justify-center">
            <label
              htmlFor="file-upload"
              className="relative cursor-pointer rounded-md font-medium text-primary-700 hover:text-primary-800 focus-within:outline-none"
            >
              <span>Choose files</span>
              <input id="file-upload" name="file-upload" type="file" multiple className="sr-only" onChange={handleSelect} />
            </label>
            <p className="pl-1">or drag and drop</p>
          </div>
          <p className="text-xs text-gray-500">
            Up to {formatBytes(maxFileSize)} each. Interrupted uploads resume where they stopped.
          </p>
        </div>
      </div>

      {items.length > 0 && (
        <div className="mt-4">
          <div className="flex justify-between items-center mb-2">
            <h3 className="text-sm font-medium text-gray-900">Transfers</h3>
            {finished && (
              <button onClick={onClearFinished} className="text-xs text-gray-600 hover:text-gray-900 underline">
                Clear finished
              </button>
            )}
          </div>
          <ul className="space-y-3" aria-label="Upload queue">
            {items.map((item) => {
              const active = ['hashing', 'uploading', 'finishing', 'queued'].includes(item.status);
              return (
                <li key={item.id} className="rounded border border-gray-200 p-3" data-testid="upload-item">
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-gray-900">{item.file.name}</p>
                      <p className="text-xs text-gray-500">
                        <span data-testid="upload-status">{STATUS_TEXT[item.status]}</span>
                        {' · '}
                        {formatBytes(item.done)} of {formatBytes(item.total)}
                        {item.status !== 'hashing' && item.skippedChunks > 0 && ' · some parts already in your vault'}
                        {item.status === 'queued' && item.resumable && ' · will resume'}
                      </p>
                      {item.error && (
                        <p role="alert" className="text-xs text-red-600">
                          {item.error}
                        </p>
                      )}
                    </div>
                    <div className="flex shrink-0 gap-1">
                      {active && item.status !== 'queued' && (
                        <button
                          onClick={() => onPause(item.id)}
                          aria-label={`Pause ${item.file.name}`}
                          className="rounded p-1 text-gray-600 hover:bg-gray-100"
                        >
                          <PauseIcon className="h-4 w-4" />
                        </button>
                      )}
                      {(item.status === 'paused' || (item.status === 'error' && item.file.size <= maxFileSize)) && (
                        <button
                          onClick={() => onResume(item.id)}
                          aria-label={`Resume ${item.file.name}`}
                          className="rounded p-1 text-gray-600 hover:bg-gray-100"
                        >
                          <PlayIcon className="h-4 w-4" />
                        </button>
                      )}
                      {item.status !== 'done' && item.status !== 'cancelled' && (
                        <button
                          onClick={() => onCancel(item.id)}
                          aria-label={`Cancel ${item.file.name}`}
                          className="rounded p-1 text-gray-600 hover:bg-gray-100"
                        >
                          <XMarkIcon className="h-4 w-4" />
                        </button>
                      )}
                    </div>
                  </div>
                  <div
                    className="mt-2 h-2 w-full rounded bg-gray-200"
                    role="progressbar"
                    aria-label={`${item.file.name} progress`}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={percent(item)}
                  >
                    <div
                      className={`h-2 rounded ${item.status === 'error' ? 'bg-red-500' : item.status === 'done' ? 'bg-green-500' : 'bg-primary-600'}`}
                      style={{ width: `${percent(item)}%` }}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
};

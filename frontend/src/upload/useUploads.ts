import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { errorMessage } from '../services/api';
import { FILE_QUERY_KEYS } from '../services/fileService';
import { VaultFile } from '../types/file';
import { cancelUpload, hasResumeRecord, isAbort, UploadProgress, uploadFile } from './chunkedUploader';

export type UploadStatus = 'queued' | 'hashing' | 'uploading' | 'finishing' | 'paused' | 'done' | 'error' | 'cancelled';

export interface UploadItem {
  id: string;
  file: File;
  folderId?: string;
  status: UploadStatus;
  done: number;
  total: number;
  skippedChunks: number;
  resumable: boolean;
  error?: string;
  result?: VaultFile;
}

interface Config {
  username: string;
  chunkSize: number;
  maxFileSize: number;
  /** Files uploading at once; the rest wait in the queue. */
  parallelFiles?: number;
  uploader?: typeof uploadFile;
}

let nextId = 0;

export function useUploads({ username, chunkSize, maxFileSize, parallelFiles = 2, uploader = uploadFile }: Config) {
  const queryClient = useQueryClient();
  const [items, setItems] = useState<UploadItem[]>([]);
  const controllers = useRef(new Map<string, AbortController>());
  const itemsRef = useRef(items);
  itemsRef.current = items;

  const patch = useCallback((id: string, change: Partial<UploadItem>) => {
    setItems((current) => current.map((item) => (item.id === id ? { ...item, ...change } : item)));
  }, []);

  const run = useCallback(
    async (item: UploadItem) => {
      const controller = new AbortController();
      controllers.current.set(item.id, controller);
      patch(item.id, { status: 'hashing', error: undefined });
      try {
        const result = await uploader({
          file: item.file,
          folderId: item.folderId,
          chunkSize,
          username,
          signal: controller.signal,
          onProgress: (p: UploadProgress) =>
            patch(item.id, { status: p.phase, done: p.done, total: p.total, skippedChunks: p.skippedChunks }),
        });
        patch(item.id, { status: 'done', done: item.file.size, result });
        FILE_QUERY_KEYS.forEach((queryKey) => queryClient.invalidateQueries({ queryKey }));
      } catch (error) {
        if (isAbort(error) || controller.signal.aborted) {
          // paused or cancelled: the action that aborted set the status
          return;
        }
        patch(item.id, { status: 'error', error: errorMessage(error, 'Upload failed. You can retry it.') });
      } finally {
        controllers.current.delete(item.id);
      }
    },
    [chunkSize, username, uploader, patch, queryClient],
  );

  // Start queued uploads while fewer than `parallelFiles` are active.
  useEffect(() => {
    const active = items.filter((i) => ['hashing', 'uploading', 'finishing'].includes(i.status)).length;
    const startable = items.filter((i) => i.status === 'queued').slice(0, Math.max(0, parallelFiles - active));
    startable.forEach((item) => {
      patch(item.id, { status: 'hashing' });
      run(item);
    });
  }, [items, parallelFiles, patch, run]);

  const add = useCallback(
    (files: File[], folderId?: string) => {
      const added: UploadItem[] = files.map((file) => {
        const tooBig = file.size > maxFileSize;
        return {
          id: `u${(nextId += 1)}`,
          file,
          folderId,
          status: tooBig ? 'error' : 'queued',
          done: 0,
          total: file.size,
          skippedChunks: 0,
          resumable: !tooBig && hasResumeRecord(username, file, folderId),
          error: tooBig ? 'This file is larger than the upload limit.' : undefined,
        };
      });
      setItems((current) => [...current, ...added]);
    },
    [maxFileSize, username],
  );

  const pause = useCallback(
    (id: string) => {
      patch(id, { status: 'paused' });
      controllers.current.get(id)?.abort();
    },
    [patch],
  );

  const resume = useCallback((id: string) => patch(id, { status: 'queued', error: undefined }), [patch]);

  const cancel = useCallback(
    (id: string) => {
      const item = itemsRef.current.find((i) => i.id === id);
      patch(id, { status: 'cancelled' });
      controllers.current.get(id)?.abort();
      if (item) cancelUpload(username, item.file, item.folderId);
    },
    [patch, username],
  );

  const clearFinished = useCallback(
    () => setItems((current) => current.filter((i) => !['done', 'cancelled'].includes(i.status))),
    [],
  );

  // Abort everything on unmount (e.g. sign-out); resume records stay.
  useEffect(() => {
    const map = controllers.current;
    return () => map.forEach((controller) => controller.abort());
  }, []);

  return { items, add, pause, resume, cancel, clearFinished };
}

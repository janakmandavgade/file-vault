import { isClientError } from '../services/api';
import { uploadService } from '../services/fileService';
import { UploadSession, VaultFile } from '../types/file';
import { hashChunks } from './hashing';

export type UploadPhase = 'hashing' | 'uploading' | 'finishing';

export interface UploadProgress {
  phase: UploadPhase;
  /** Bytes hashed (hashing) or bytes on the server (uploading). */
  done: number;
  total: number;
  /** Chunks the server already had (deduplicated for this user). */
  skippedChunks: number;
}

export interface UploadOptions {
  file: File;
  folderId?: string;
  chunkSize: number;
  /** Scopes resume records to the signed-in user. */
  username: string;
  signal?: AbortSignal;
  onProgress?: (progress: UploadProgress) => void;
  concurrency?: number;
  maxRetries?: number;
  /** Injectable for tests. */
  sleep?: (ms: number) => Promise<void>;
}

const RESUME_PREFIX = 'vault-upload:';

interface ResumeRecord {
  uploadId: string;
  hashes: string[];
  folderId?: string;
  savedAt: number;
}

export const resumeKey = (username: string, file: File, folderId?: string) =>
  `${RESUME_PREFIX}${username}:${folderId ?? 'root'}:${file.name}:${file.size}:${file.lastModified}`;

const loadRecord = (key: string): ResumeRecord | null => {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as ResumeRecord) : null;
  } catch {
    return null;
  }
};

const saveRecord = (key: string, record: ResumeRecord) => {
  try {
    window.localStorage.setItem(key, JSON.stringify(record));
  } catch {
    // storage full or disabled: the upload still works, it just can't resume after a reload
  }
};

export const forgetRecord = (key: string) => {
  try {
    window.localStorage.removeItem(key);
  } catch {
    // ignore
  }
};

/** Resume records for this user (e.g. to offer "resume" after a reload). */
export const hasResumeRecord = (username: string, file: File, folderId?: string) =>
  loadRecord(resumeKey(username, file, folderId)) !== null;

export const isAbort = (error: unknown) =>
  (error instanceof DOMException && error.name === 'AbortError') ||
  (typeof error === 'object' && error !== null && (error as { code?: string }).code === 'ERR_CANCELED');

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

async function withRetries<T>(
  fn: () => Promise<T>,
  maxRetries: number,
  signal: AbortSignal | undefined,
  sleep: (ms: number) => Promise<void>,
): Promise<T> {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await fn();
    } catch (error) {
      if (isAbort(error) || signal?.aborted || isClientError(error) || attempt >= maxRetries) throw error;
      await sleep(Math.min(500 * 2 ** attempt, 8000));
    }
  }
}

async function openSession(options: UploadOptions, key: string): Promise<{ session: UploadSession; hashes: string[] }> {
  const { file, folderId, chunkSize, signal, onProgress } = options;
  const saved = loadRecord(key);
  if (saved) {
    try {
      const session = await uploadService.status(saved.uploadId);
      if (session.status === 'open' && session.chunk_size === chunkSize && session.size === file.size) {
        return { session, hashes: saved.hashes };
      }
    } catch (error) {
      if (isAbort(error)) throw error;
      // expired or unknown: start over below
    }
    forgetRecord(key);
  }
  const hashes = await hashChunks(
    file,
    chunkSize,
    (hashed) => onProgress?.({ phase: 'hashing', done: hashed, total: file.size, skippedChunks: 0 }),
    signal,
  );
  const session = await uploadService.start({
    name: file.name,
    size: file.size,
    file_type: file.type || undefined,
    folder: folderId,
    chunk_size: chunkSize,
    chunk_hashes: hashes,
  });
  saveRecord(key, { uploadId: session.id, hashes, folderId, savedAt: Date.now() });
  return { session, hashes };
}

/**
 * Upload a file with the resumable, deduplicated chunk protocol:
 * hash chunks -> open (or resume) a session -> PUT only the chunks the server
 * asks for, a few in parallel with retries -> complete.
 *
 * Aborting (pause) keeps the resume record, so calling uploadFile again with
 * the same file continues where it stopped, even after a page reload.
 */
export async function uploadFile(options: UploadOptions): Promise<VaultFile> {
  const { file, chunkSize, signal, onProgress } = options;
  const concurrency = options.concurrency ?? 3;
  const maxRetries = options.maxRetries ?? 5;
  const sleep = options.sleep ?? defaultSleep;
  const key = resumeKey(options.username, file, options.folderId);

  const { session } = await openSession(options, key);
  const chunkCount = session.chunk_count;
  const lengthOf = (index: number) => Math.min(chunkSize, file.size - index * chunkSize);

  let missing = session.missing;
  const skippedChunks = chunkCount - missing.length;
  let confirmed = 0;
  for (let i = 0; i < chunkCount; i += 1) if (!missing.includes(i)) confirmed += lengthOf(i);
  const inFlight = new Map<number, number>();
  const report = () => {
    let pending = 0;
    inFlight.forEach((loaded) => {
      pending += loaded;
    });
    onProgress?.({ phase: 'uploading', done: Math.min(file.size, confirmed + pending), total: file.size, skippedChunks });
  };
  report();

  const sendAll = async (indexes: number[]) => {
    const queue = [...indexes];
    const worker = async () => {
      while (queue.length) {
        if (signal?.aborted) throw new DOMException('Upload paused or cancelled', 'AbortError');
        const index = queue.shift() as number;
        const start = index * chunkSize;
        const blob = file.slice(start, start + lengthOf(index));
        await withRetries(
          () =>
            uploadService.putChunk(session.id, index, blob, {
              signal,
              onProgress: (loaded) => {
                inFlight.set(index, loaded);
                report();
              },
            }),
          maxRetries,
          signal,
          sleep,
        );
        inFlight.delete(index);
        confirmed += lengthOf(index);
        report();
      }
    };
    await Promise.all(Array.from({ length: Math.min(concurrency, queue.length) }, worker));
  };

  for (let round = 0; round < 3; round += 1) {
    await sendAll(missing);
    onProgress?.({ phase: 'finishing', done: file.size, total: file.size, skippedChunks });
    try {
      const result = await withRetries(() => uploadService.complete(session.id), maxRetries, signal, sleep);
      forgetRecord(key);
      return result;
    } catch (error) {
      const response = (error as { response?: { status: number; data?: { missing?: number[] } } }).response;
      if (response?.status === 409 && response.data?.missing?.length) {
        missing = response.data.missing; // the server lost some chunks: send them again
        continue;
      }
      throw error;
    }
  }
  throw new Error('The server kept reporting missing chunks.');
}

/** Cancel for good: drop the server session and the resume record. */
export async function cancelUpload(username: string, file: File, folderId?: string): Promise<void> {
  const key = resumeKey(username, file, folderId);
  const saved = loadRecord(key);
  forgetRecord(key);
  if (saved) {
    try {
      await uploadService.abort(saved.uploadId);
    } catch {
      // already gone
    }
  }
}

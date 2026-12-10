import { uploadService } from '../services/fileService';
import { httpError, makeFile } from '../test/utils';
import { cancelUpload, hasResumeRecord, resumeKey, uploadFile } from './chunkedUploader';
import { hashChunks } from './hashing';

jest.mock('./hashing', () => ({ hashChunks: jest.fn() }));
jest.mock('../services/fileService', () => ({
  ...jest.requireActual('../services/fileService'),
  uploadService: { start: jest.fn(), status: jest.fn(), putChunk: jest.fn(), complete: jest.fn(), abort: jest.fn() },
}));

const svc = uploadService as jest.Mocked<typeof uploadService>;
const hash = hashChunks as jest.MockedFunction<typeof hashChunks>;
const noSleep = () => Promise.resolve();

// 10 bytes, chunk size 4 -> chunks of 4, 4, 2.
const file = () => new File(['abcdefghij'], 'notes.txt', { type: 'text/plain', lastModified: 1000 });
const HASHES = ['h0', 'h1', 'h2'];

const session = (missing: number[], overrides = {}) => ({
  id: 'up-1', name: 'notes.txt', folder: 'root', size: 10, chunk_size: 4, chunk_count: 3, status: 'open' as const,
  created_at: '', expires_at: '', missing, ...overrides,
});

const sentIndexes = () => svc.putChunk.mock.calls.map((call) => call[1]).sort();

beforeEach(() => {
  jest.resetAllMocks();
  window.localStorage.clear();
  hash.mockResolvedValue(HASHES);
  svc.putChunk.mockResolvedValue({ index: 0, missing: [] });
  svc.complete.mockResolvedValue(makeFile({ name: 'notes.txt' }));
});

const run = (extra = {}) =>
  uploadFile({ file: file(), chunkSize: 4, username: 'alice', sleep: noSleep, ...extra });

describe('uploadFile', () => {
  it('hashes, uploads only missing chunks, completes and forgets the resume record', async () => {
    svc.start.mockResolvedValue(session([0, 2]));
    const progress: number[] = [];
    const result = await run({ onProgress: (p: { done: number }) => progress.push(p.done) });
    expect(result.name).toBe('notes.txt');
    expect(svc.start).toHaveBeenCalledWith(expect.objectContaining({ name: 'notes.txt', size: 10, chunk_size: 4, chunk_hashes: HASHES }));
    expect(sentIndexes()).toEqual([0, 2]);
    const bodies = svc.putChunk.mock.calls.map((c) => (c[2] as Blob).size).sort();
    expect(bodies).toEqual([2, 4]);
    expect(svc.complete).toHaveBeenCalledWith('up-1');
    expect(progress[progress.length - 1]).toBe(10);
    expect(hasResumeRecord('alice', file())).toBe(false);
  });

  it('resumes an interrupted upload without re-hashing', async () => {
    window.localStorage.setItem(resumeKey('alice', file()), JSON.stringify({ uploadId: 'up-1', hashes: HASHES, savedAt: 0 }));
    svc.status.mockResolvedValue(session([1]));
    await run();
    expect(hash).not.toHaveBeenCalled();
    expect(svc.start).not.toHaveBeenCalled();
    expect(sentIndexes()).toEqual([1]);
  });

  it('starts over when the saved session expired', async () => {
    window.localStorage.setItem(resumeKey('alice', file()), JSON.stringify({ uploadId: 'old', hashes: HASHES, savedAt: 0 }));
    svc.status.mockRejectedValue(httpError(410));
    svc.start.mockResolvedValue(session([0, 1, 2]));
    await run();
    expect(hash).toHaveBeenCalled();
    expect(sentIndexes()).toEqual([0, 1, 2]);
  });

  it('retries transient failures', async () => {
    svc.start.mockResolvedValue(session([0]));
    svc.putChunk.mockRejectedValueOnce(httpError(503)).mockRejectedValueOnce(new Error('network')).mockResolvedValue({ index: 0, missing: [] });
    await run();
    expect(svc.putChunk).toHaveBeenCalledTimes(3);
  });

  it('does not retry client errors and keeps the record for later', async () => {
    svc.start.mockResolvedValue(session([0]));
    svc.putChunk.mockRejectedValue(httpError(422, { code: 'hash_mismatch' }));
    await expect(run()).rejects.toBeTruthy();
    expect(svc.putChunk).toHaveBeenCalledTimes(1);
    expect(hasResumeRecord('alice', file())).toBe(true);
  });

  it('re-sends chunks the server reports missing at completion', async () => {
    svc.start.mockResolvedValue(session([]));
    svc.complete.mockRejectedValueOnce(httpError(409, { missing: [2] })).mockResolvedValue(makeFile());
    await run();
    expect(sentIndexes()).toEqual([2]);
    expect(svc.complete).toHaveBeenCalledTimes(2);
  });

  it('pausing (abort) keeps the resume record', async () => {
    svc.start.mockResolvedValue(session([0, 1, 2]));
    const controller = new AbortController();
    svc.putChunk.mockImplementation(async () => {
      controller.abort();
      throw new DOMException('aborted', 'AbortError');
    });
    await expect(run({ signal: controller.signal })).rejects.toMatchObject({ name: 'AbortError' });
    expect(svc.complete).not.toHaveBeenCalled();
    expect(hasResumeRecord('alice', file())).toBe(true);
  });

  it('cancelUpload aborts the server session and forgets the record', async () => {
    window.localStorage.setItem(resumeKey('alice', file()), JSON.stringify({ uploadId: 'up-9', hashes: HASHES, savedAt: 0 }));
    svc.abort.mockResolvedValue();
    await cancelUpload('alice', file());
    expect(svc.abort).toHaveBeenCalledWith('up-9');
    expect(hasResumeRecord('alice', file())).toBe(false);
  });

  it('keeps resume records per user', () => {
    expect(resumeKey('alice', file())).not.toEqual(resumeKey('bob', file()));
  });
});

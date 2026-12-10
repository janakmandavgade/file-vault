import { createSHA256 } from 'hash-wasm';

/** Read part of a file. FileReader works in every browser (and jsdom). */
export const readSlice = (blob: Blob): Promise<ArrayBuffer> =>
  new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(blob);
  });

const abortError = () => new DOMException('Upload paused or cancelled', 'AbortError');

/**
 * SHA-256 of every `chunkSize` slice of the file, in order. Uses hash-wasm
 * (WebAssembly), which also works on plain-HTTP origins where
 * crypto.subtle is unavailable. One slice is in memory at a time.
 */
export async function hashChunks(
  file: Blob,
  chunkSize: number,
  onProgress?: (hashedBytes: number) => void,
  signal?: AbortSignal,
): Promise<string[]> {
  const hasher = await createSHA256();
  const hashes: string[] = [];
  for (let start = 0; start < file.size; start += chunkSize) {
    if (signal?.aborted) throw abortError();
    const end = Math.min(start + chunkSize, file.size);
    const data = new Uint8Array(await readSlice(file.slice(start, end)));
    hasher.init();
    hasher.update(data);
    hashes.push(hasher.digest('hex'));
    onProgress?.(end);
  }
  return hashes;
}

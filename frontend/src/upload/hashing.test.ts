import { hashChunks } from './hashing';

// SHA-256 test vectors.
const SHA_ABC = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad';
const SHA_EMPTY_INPUT_CHUNKS: string[] = [];

describe('hashChunks', () => {
  it('hashes each chunk', async () => {
    const blob = new Blob(['abcabc']);
    const progress: number[] = [];
    const hashes = await hashChunks(blob, 3, (n) => progress.push(n));
    expect(hashes).toEqual([SHA_ABC, SHA_ABC]);
    expect(progress).toEqual([3, 6]);
  });

  it('returns no hashes for an empty file', async () => {
    expect(await hashChunks(new Blob([]), 4)).toEqual(SHA_EMPTY_INPUT_CHUNKS);
  });

  it('stops when aborted', async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(hashChunks(new Blob(['abc']), 1, undefined, controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
  });
});

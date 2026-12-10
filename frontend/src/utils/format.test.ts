import { formatBytes, maxKbToBytes, minKbToBytes } from './format';

describe('formatBytes', () => {
  it.each([
    [0, '0 B'],
    [1, '1 B'],
    [1023, '1023 B'],
    [1024, '1.00 KB'],
    [1536, '1.50 KB'],
    [10 * 1024 * 1024, '10.00 MB'],
    [5 * 1024 ** 3, '5.00 GB'],
    [3 * 1024 ** 5, '3072.00 TB'], // capped at the largest unit
  ])('%d bytes is %s', (bytes, expected) => {
    expect(formatBytes(bytes)).toBe(expected);
  });
});

describe('KB to bytes for inclusive size filters', () => {
  it('converts whole KB exactly', () => {
    expect(minKbToBytes('16')).toBe(16 * 1024);
    expect(maxKbToBytes('16')).toBe(16 * 1024);
  });

  it('rounds the min up and the max down to whole bytes', () => {
    // 0.1 KB = 102.4 bytes: a 102-byte file is below the min, a 103-byte one is above the max.
    expect(minKbToBytes('0.1')).toBe(103);
    expect(maxKbToBytes('0.1')).toBe(102);
    expect(minKbToBytes('1.5')).toBe(1536);
    expect(maxKbToBytes('1.5')).toBe(1536);
  });

  it('keeps zero', () => {
    expect(minKbToBytes('0')).toBe(0);
    expect(maxKbToBytes('0')).toBe(0);
  });

  it.each(['', 'abc', '-1', '-0.5'])('treats %p as no bound', (value) => {
    expect(minKbToBytes(value)).toBeUndefined();
    expect(maxKbToBytes(value)).toBeUndefined();
  });

  it('includes files exactly at both bounds', () => {
    const inRange = (size: number, min: string, max: string) =>
      size >= minKbToBytes(min)! && size <= maxKbToBytes(max)!;
    expect(inRange(16 * 1024, '16', '32')).toBe(true);
    expect(inRange(32 * 1024, '16', '32')).toBe(true);
    expect(inRange(16 * 1024 - 1, '16', '32')).toBe(false);
    expect(inRange(32 * 1024 + 1, '16', '32')).toBe(false);
  });
});

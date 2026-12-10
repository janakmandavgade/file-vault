const UNITS = ['B', 'KB', 'MB', 'GB', 'TB'];

export const formatBytes = (bytes: number): string => {
  if (!bytes) return '0 B';
  const exponent = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), UNITS.length - 1);
  const value = bytes / Math.pow(1024, exponent);
  return `${value.toFixed(exponent === 0 ? 0 : 2)} ${UNITS[exponent]}`;
};

// Size filters are typed in KB and sent in bytes; the backend bounds are
// inclusive (size >= min_size, size <= max_size). Files have whole-byte sizes,
// so the min rounds up and the max rounds down: "min 0.1 KB" (102.4 bytes)
// must not let in a 102-byte file. Multiplying by 1024 is exact in floating point.
const parseKb = (value: string): number | undefined => {
  const parsed = parseFloat(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : undefined;
};

export const minKbToBytes = (value: string): number | undefined => {
  const kb = parseKb(value);
  return kb === undefined ? undefined : Math.ceil(kb * 1024);
};

export const maxKbToBytes = (value: string): number | undefined => {
  const kb = parseKb(value);
  return kb === undefined ? undefined : Math.floor(kb * 1024);
};

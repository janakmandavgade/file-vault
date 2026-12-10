export interface VaultFile {
  id: string;
  name: string;
  folder: string;
  size: number;
  file_type: string;
  content_hash: string;
  uploaded_at: string;
  updated_at: string;
  download_url: string;
}

export interface Folder {
  id: string;
  name: string;
  parent: string | null;
  created_at: string;
}

export interface FolderDetail extends Folder {
  path: { id: string; name: string }[];
  is_root: boolean;
}

export interface Paginated<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export type FileOrdering = '-uploaded_at' | 'uploaded_at' | '-size' | 'size' | 'name' | '-name';

export interface FileFilters {
  search: string;
  file_type: string[];
  min_size?: number; // bytes
  max_size?: number; // bytes
  uploaded_after: string; // YYYY-MM-DD
  uploaded_before: string; // YYYY-MM-DD
  ordering: FileOrdering;
}

export const DEFAULT_FILTERS: FileFilters = {
  search: '',
  file_type: [],
  uploaded_after: '',
  uploaded_before: '',
  ordering: '-uploaded_at',
};

/** True when any search/filter (not just ordering) is set: the browser then
 * searches the whole account instead of showing one folder. */
export const filtersActive = (f: FileFilters): boolean =>
  !!f.search.trim() ||
  f.file_type.length > 0 ||
  f.min_size !== undefined ||
  f.max_size !== undefined ||
  !!f.uploaded_after ||
  !!f.uploaded_before;

export interface GlobalStats {
  logical_bytes: number;
  unique_chunks: number;
  physical_bytes: number;
  saved_bytes: number;
  savings_percent: number;
}

export interface StorageStats {
  file_count: number;
  folder_count: number;
  used_bytes: number;
  quota_bytes: number;
  /** The user's own files only. */
  logical_bytes: number;
  physical_bytes: number;
  unique_chunks: number;
  saved_bytes: number;
  savings_percent: number;
  duplicate_files: number;
  global?: GlobalStats;
}

export interface Me {
  id: number;
  username: string;
  is_staff: boolean;
  used_bytes: number;
  quota_bytes: number;
  root_folder_id: string;
  limits: { chunk_size: number; max_file_size: number };
}

export interface UploadSession {
  id: string;
  name: string;
  folder: string;
  size: number;
  chunk_size: number;
  chunk_count: number;
  status: 'open' | 'complete';
  created_at: string;
  expires_at: string;
  missing: number[];
  file?: string;
}

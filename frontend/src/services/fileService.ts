import { FileFilters, Folder, FolderDetail, Paginated, StorageStats, UploadSession, VaultFile } from '../types/file';
import { api } from './api';

export const PAGE_SIZE = 50;

// Other devices of the same user may change files; refresh in the background.
export const REFRESH_INTERVAL_MS = 10000;

const toParams = (filters: FileFilters, page: number, folderId?: string) => {
  const params: Record<string, string | number> = { page, page_size: PAGE_SIZE, ordering: filters.ordering };
  if (folderId) params.folder = folderId;
  if (filters.search.trim()) params.search = filters.search.trim();
  if (filters.file_type.length) params.file_type = filters.file_type.join(',');
  if (filters.min_size !== undefined) params.min_size = filters.min_size;
  if (filters.max_size !== undefined) params.max_size = filters.max_size;
  if (filters.uploaded_after) params.uploaded_after = filters.uploaded_after;
  if (filters.uploaded_before) params.uploaded_before = filters.uploaded_before;
  return params;
};

export const fileService = {
  async getFiles(filters: FileFilters, page: number, folderId?: string): Promise<Paginated<VaultFile>> {
    const response = await api.get('/files/', { params: toParams(filters, page, folderId) });
    return response.data;
  },
  async getStats(): Promise<StorageStats> {
    return (await api.get('/files/stats/')).data;
  },
  async getFileTypes(): Promise<string[]> {
    return (await api.get('/files/types/')).data;
  },
  async deleteFile(id: string): Promise<void> {
    await api.delete(`/files/${id}/`);
  },
  async updateFile(id: string, patch: { name?: string; folder?: string }): Promise<VaultFile> {
    return (await api.patch(`/files/${id}/`, patch)).data;
  },
};

export const folderService = {
  async children(parentId?: string): Promise<Folder[]> {
    return (await api.get('/folders/', { params: parentId ? { parent: parentId } : {} })).data;
  },
  async all(): Promise<Folder[]> {
    return (await api.get('/folders/', { params: { all: 1 } })).data;
  },
  async get(id: string): Promise<FolderDetail> {
    return (await api.get(`/folders/${id}/`)).data;
  },
  async create(name: string, parent?: string): Promise<Folder> {
    return (await api.post('/folders/', parent ? { name, parent } : { name })).data;
  },
  async update(id: string, patch: { name?: string; parent?: string }): Promise<Folder> {
    return (await api.patch(`/folders/${id}/`, patch)).data;
  },
  async remove(id: string): Promise<void> {
    await api.delete(`/folders/${id}/`);
  },
};

export interface UploadManifest {
  name: string;
  size: number;
  file_type?: string;
  folder?: string;
  chunk_size: number;
  chunk_hashes: string[];
}

export const uploadService = {
  async start(manifest: UploadManifest): Promise<UploadSession> {
    return (await api.post('/uploads/', manifest)).data;
  },
  async status(id: string): Promise<UploadSession> {
    return (await api.get(`/uploads/${id}/`)).data;
  },
  async putChunk(
    id: string,
    index: number,
    body: Blob,
    options: { signal?: AbortSignal; onProgress?: (loaded: number) => void } = {},
  ): Promise<{ index: number; missing: number[] }> {
    const response = await api.put(`/uploads/${id}/chunks/${index}/`, body, {
      headers: { 'Content-Type': 'application/octet-stream' },
      signal: options.signal,
      onUploadProgress: (event) => options.onProgress?.(event.loaded),
    });
    return response.data;
  },
  async complete(id: string): Promise<VaultFile> {
    return (await api.post(`/uploads/${id}/complete/`)).data;
  },
  async abort(id: string): Promise<void> {
    await api.delete(`/uploads/${id}/`);
  },
};

// Query keys whose data changes after an upload, delete, rename or move.
export const FILE_QUERY_KEYS = [['files'], ['folders'], ['folder'], ['file-stats'], ['file-types'], ['me']];

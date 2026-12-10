import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowDownTrayIcon,
  DocumentIcon,
  FolderIcon,
  FolderPlusIcon,
  PencilSquareIcon,
  ArrowsRightLeftIcon,
  TrashIcon,
} from '@heroicons/react/24/outline';
import { errorMessage } from '../services/api';
import { FILE_QUERY_KEYS, fileService, folderService, PAGE_SIZE } from '../services/fileService';
import { FileFilters, filtersActive, Folder, VaultFile } from '../types/file';
import { formatBytes } from '../utils/format';

interface FileBrowserProps {
  folderId: string;
  rootFolderId: string;
  filters: FileFilters;
  page: number;
  onPageChange: (page: number) => void;
}

type Target = { kind: 'file'; item: VaultFile } | { kind: 'folder'; item: Folder };

const folderPath = (folder: Folder, byId: Map<string, Folder>): string => {
  const names: string[] = [];
  let node: Folder | undefined = folder;
  while (node) {
    names.unshift(node.name);
    node = node.parent ? byId.get(node.parent) : undefined;
  }
  return '/' + names.join('/');
};

const btn =
  'inline-flex items-center px-2.5 py-1.5 border border-gray-300 text-xs font-medium rounded text-gray-700 bg-white hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-primary-500';

export const FileBrowser: React.FC<FileBrowserProps> = ({ folderId, rootFolderId, filters, page, onPageChange }) => {
  const queryClient = useQueryClient();
  const searching = filtersActive(filters);
  const [notice, setNotice] = useState<string | null>(null);
  const [moving, setMoving] = useState<Target | null>(null);
  const [newFolder, setNewFolder] = useState<string | null>(null);

  const folder = useQuery({ queryKey: ['folder', folderId], queryFn: () => folderService.get(folderId) });
  const subfolders = useQuery({
    queryKey: ['folders', folderId],
    queryFn: () => folderService.children(folderId),
    enabled: !searching,
  });
  const files = useQuery({
    queryKey: ['files', searching ? 'all' : folderId, filters, page],
    queryFn: () => fileService.getFiles(filters, page, searching ? undefined : folderId),
    placeholderData: keepPreviousData,
  });
  const allFolders = useQuery({ queryKey: ['folders', 'all'], queryFn: folderService.all, enabled: !!moving });

  useEffect(() => {
    if (page > 1 && files.data && files.data.results.length === 0 && files.data.count > 0) onPageChange(1);
  }, [files.data, page, onPageChange]);

  const invalidate = () => FILE_QUERY_KEYS.forEach((queryKey) => queryClient.invalidateQueries({ queryKey }));
  const mutation = useMutation({
    mutationFn: (action: () => Promise<unknown>) => action(),
    onSuccess: invalidate,
    onError: (error) => setNotice(errorMessage(error, 'That did not work. Please try again.')),
  });
  const act = (action: () => Promise<unknown>) => {
    setNotice(null);
    mutation.mutate(action);
  };

  const rename = (target: Target) => {
    const name = window.prompt(`Rename "${target.item.name}" to:`, target.item.name);
    if (!name || name === target.item.name) return;
    act(() =>
      target.kind === 'file'
        ? fileService.updateFile(target.item.id, { name })
        : folderService.update(target.item.id, { name }),
    );
  };

  const remove = (target: Target) => {
    const what = target.kind === 'folder' ? `folder "${target.item.name}" and everything in it` : `"${target.item.name}"`;
    if (!window.confirm(`Delete ${what}?`)) return;
    act(() => (target.kind === 'file' ? fileService.deleteFile(target.item.id) : folderService.remove(target.item.id)));
  };

  const moveTo = (destination: string) => {
    if (!moving) return;
    const target = moving;
    setMoving(null);
    act(() =>
      target.kind === 'file'
        ? fileService.updateFile(target.item.id, { folder: destination })
        : folderService.update(target.item.id, { parent: destination }),
    );
  };

  const createFolder = (event: React.FormEvent) => {
    event.preventDefault();
    const name = (newFolder ?? '').trim();
    if (!name) return;
    setNewFolder(null);
    act(() => folderService.create(name, folderId));
  };

  const path = folder.data?.path ?? [];
  const count = files.data?.count ?? 0;
  const totalPages = Math.max(1, Math.ceil(count / PAGE_SIZE));
  const byId = new Map((allFolders.data ?? []).map((f) => [f.id, f]));

  return (
    <div className="p-6">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
        <nav aria-label="Breadcrumb" className="text-sm">
          {searching ? (
            <h2 className="text-xl font-semibold text-gray-900">Search results</h2>
          ) : (
            <ol className="flex flex-wrap items-center gap-1 text-gray-600">
              {path.map((crumb, i) => (
                <li key={crumb.id} className="flex items-center gap-1">
                  {i > 0 && <span aria-hidden="true">/</span>}
                  {i === path.length - 1 ? (
                    <span className="text-xl font-semibold text-gray-900">{crumb.name || 'My files'}</span>
                  ) : (
                    <Link to={i === 0 ? '/' : `/f/${crumb.id}`} className="hover:underline">
                      {crumb.name || 'My files'}
                    </Link>
                  )}
                </li>
              ))}
            </ol>
          )}
        </nav>
        <div className="flex items-center gap-3">
          <p className="text-sm text-gray-500">
            {files.isLoading ? 'Loading…' : `${count} ${count === 1 ? 'file' : 'files'}${searching ? ' match' : ''}`}
          </p>
          {!searching && (
            <button className={btn} onClick={() => setNewFolder('')}>
              <FolderPlusIcon className="h-4 w-4 mr-1" /> New folder
            </button>
          )}
        </div>
      </div>

      {newFolder !== null && (
        <form onSubmit={createFolder} className="mb-4 flex gap-2">
          <input
            autoFocus
            aria-label="Folder name"
            value={newFolder}
            onChange={(e) => setNewFolder(e.target.value)}
            maxLength={255}
            placeholder="Folder name"
            className="flex-1 rounded-md border border-gray-300 px-3 py-1.5 text-sm"
          />
          <button type="submit" className={btn}>
            Create
          </button>
          <button type="button" className={btn} onClick={() => setNewFolder(null)}>
            Cancel
          </button>
        </form>
      )}

      {notice && (
        <div role="alert" className="mb-4 flex justify-between rounded bg-red-50 p-3 text-sm text-red-700">
          <span>{notice}</span>
          <button className="underline" onClick={() => setNotice(null)}>
            Dismiss
          </button>
        </div>
      )}

      {moving && (
        <div className="mb-4 rounded border border-primary-200 bg-primary-50 p-3 text-sm" role="dialog" aria-label="Move">
          <label htmlFor="move-target" className="block mb-1 font-medium">
            Move “{moving.item.name}” to:
          </label>
          <div className="flex gap-2">
            <select
              id="move-target"
              className="flex-1 rounded-md border border-gray-300 px-2 py-1"
              defaultValue=""
              onChange={(e) => e.target.value && moveTo(e.target.value)}
            >
              <option value="" disabled>
                Choose a folder…
              </option>
              <option value={rootFolderId}>/ (My files)</option>
              {(allFolders.data ?? [])
                .filter((f) => !(moving.kind === 'folder' && f.id === moving.item.id))
                .map((f) => (
                  <option key={f.id} value={f.id}>
                    {folderPath(f, byId)}
                  </option>
                ))}
            </select>
            <button className={btn} onClick={() => setMoving(null)}>
              Cancel
            </button>
          </div>
        </div>
      )}

      {files.error && !files.data && (
        <p role="alert" className="rounded bg-red-50 p-3 text-sm text-red-700">
          {errorMessage(files.error, 'Failed to load files.')}
        </p>
      )}

      <ul className="divide-y divide-gray-200" aria-label="Folder contents">
        {!searching &&
          (subfolders.data ?? []).map((f) => (
            <li key={f.id} className="py-3 flex items-center gap-3" data-testid="folder-row">
              <FolderIcon className="h-7 w-7 text-amber-500 shrink-0" />
              <Link to={`/f/${f.id}`} className="flex-1 min-w-0 truncate text-sm font-medium text-gray-900 hover:underline">
                {f.name}
              </Link>
              <div className="flex gap-1">
                <button className={btn} onClick={() => rename({ kind: 'folder', item: f })} aria-label={`Rename ${f.name}`}>
                  <PencilSquareIcon className="h-4 w-4" />
                </button>
                <button className={btn} onClick={() => setMoving({ kind: 'folder', item: f })} aria-label={`Move ${f.name}`}>
                  <ArrowsRightLeftIcon className="h-4 w-4" />
                </button>
                <button className={btn} onClick={() => remove({ kind: 'folder', item: f })} aria-label={`Delete ${f.name}`}>
                  <TrashIcon className="h-4 w-4" />
                </button>
              </div>
            </li>
          ))}
        {(files.data?.results ?? []).map((file) => (
          <li key={file.id} className="py-3 flex items-center gap-3" data-testid="file-row">
            <DocumentIcon className="h-7 w-7 text-gray-400 shrink-0" />
            <div className="flex-1 min-w-0">
              <p className="truncate text-sm font-medium text-gray-900">{file.name}</p>
              <p className="text-xs text-gray-500">
                {file.file_type} · {formatBytes(file.size)} · {new Date(file.uploaded_at).toLocaleString()}
              </p>
            </div>
            <div className="flex gap-1">
              {/* A real link: the browser streams the download itself, with the
                  session cookie; the file never passes through JS memory. */}
              <a href={file.download_url} download={file.name} className={btn} aria-label={`Download ${file.name}`}>
                <ArrowDownTrayIcon className="h-4 w-4" />
              </a>
              <button className={btn} onClick={() => rename({ kind: 'file', item: file })} aria-label={`Rename ${file.name}`}>
                <PencilSquareIcon className="h-4 w-4" />
              </button>
              <button className={btn} onClick={() => setMoving({ kind: 'file', item: file })} aria-label={`Move ${file.name}`}>
                <ArrowsRightLeftIcon className="h-4 w-4" />
              </button>
              <button className={btn} onClick={() => remove({ kind: 'file', item: file })} aria-label={`Delete ${file.name}`}>
                <TrashIcon className="h-4 w-4" />
              </button>
            </div>
          </li>
        ))}
      </ul>

      {!files.isLoading && count === 0 && (searching || (subfolders.data ?? []).length === 0) && (
        <div className="text-center py-10">
          <DocumentIcon className="mx-auto h-10 w-10 text-gray-400" />
          <p className="mt-2 text-sm text-gray-500">
            {searching ? 'No matching files. Try other filters.' : 'This folder is empty. Upload files or create a folder.'}
          </p>
        </div>
      )}

      {totalPages > 1 && (
        <nav className="mt-6 flex items-center justify-between border-t border-gray-200 pt-4" aria-label="Pagination">
          <button className={btn} onClick={() => onPageChange(page - 1)} disabled={!files.data?.previous}>
            Previous
          </button>
          <span className="text-sm text-gray-600">
            Page {page} of {totalPages}
          </span>
          <button className={btn} onClick={() => onPageChange(page + 1)} disabled={!files.data?.next}>
            Next
          </button>
        </nav>
      )}
    </div>
  );
};

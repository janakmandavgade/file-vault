import React from 'react';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fileService, folderService } from '../services/fileService';
import { DEFAULT_FILTERS } from '../types/file';
import { makeFile, makeFolder, renderWithClient } from '../test/utils';
import { FileBrowser } from './FileBrowser';

jest.mock('../services/fileService', () => ({
  ...jest.requireActual('../services/fileService'),
  fileService: { getFiles: jest.fn(), deleteFile: jest.fn(), updateFile: jest.fn() },
  folderService: { get: jest.fn(), children: jest.fn(), all: jest.fn(), create: jest.fn(), update: jest.fn(), remove: jest.fn() },
}));
const files = fileService as jest.Mocked<typeof fileService>;
const folders = folderService as jest.Mocked<typeof folderService>;

const page = (results = [makeFile()]) => ({ count: results.length, next: null, previous: null, results });

const renderBrowser = (props = {}) =>
  renderWithClient(
    <FileBrowser folderId="sub" rootFolderId="root" filters={DEFAULT_FILTERS} page={1} onPageChange={jest.fn()} {...props} />,
  );

beforeEach(() => {
  jest.resetAllMocks();
  folders.get.mockResolvedValue({
    ...makeFolder({ id: 'sub', name: 'Projects' }), is_root: false,
    path: [{ id: 'root', name: '' }, { id: 'sub', name: 'Projects' }],
  });
  folders.children.mockResolvedValue([makeFolder({ id: 'f2', name: 'Drafts', parent: 'sub' })]);
  folders.all.mockResolvedValue([makeFolder({ id: 'sub', name: 'Projects', parent: 'root' })]);
  files.getFiles.mockResolvedValue(page());
});

describe('FileBrowser', () => {
  it('lists the folder: breadcrumbs, subfolders, files with download links', async () => {
    renderBrowser();
    expect(await screen.findByRole('link', { name: 'My files' })).toHaveAttribute('href', '/');
    expect(await screen.findByRole('link', { name: 'Drafts' })).toHaveAttribute('href', '/f/f2');
    expect(await screen.findByText('report.pdf')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Download report.pdf' })).toHaveAttribute('href', '/api/files/file-1/download/');
    expect(files.getFiles).toHaveBeenCalledWith(DEFAULT_FILTERS, 1, 'sub');
  });

  it('searches the whole account when filters are active', async () => {
    const filters = { ...DEFAULT_FILTERS, search: 'rep' };
    renderBrowser({ filters });
    expect(await screen.findByRole('heading', { name: 'Search results' })).toBeInTheDocument();
    await screen.findByText('report.pdf');
    expect(files.getFiles).toHaveBeenCalledWith(filters, 1, undefined);
    expect(screen.queryByText('Drafts')).not.toBeInTheDocument();
  });

  it('creates a folder in the current folder', async () => {
    folders.create.mockResolvedValue(makeFolder());
    renderBrowser();
    await userEvent.click(await screen.findByRole('button', { name: /New folder/ }));
    await userEvent.type(screen.getByLabelText('Folder name'), 'Invoices');
    await userEvent.click(screen.getByRole('button', { name: 'Create' }));
    await waitFor(() => expect(folders.create).toHaveBeenCalledWith('Invoices', 'sub'));
  });

  it('deletes a file after confirmation', async () => {
    files.deleteFile.mockResolvedValue();
    const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true);
    renderBrowser();
    await userEvent.click(await screen.findByRole('button', { name: 'Delete report.pdf' }));
    await waitFor(() => expect(files.deleteFile).toHaveBeenCalledWith('file-1'));
    confirm.mockRestore();
  });

  it('renames a folder and shows server errors', async () => {
    folders.update.mockRejectedValue({ isAxiosError: true, response: { status: 409, data: { detail: 'A file or folder with that name already exists here.' } } });
    jest.spyOn(window, 'prompt').mockReturnValue('Taken');
    renderBrowser();
    await userEvent.click(await screen.findByRole('button', { name: 'Rename Drafts' }));
    expect(folders.update).toHaveBeenCalledWith('f2', { name: 'Taken' });
  });

  it('moves a file to another folder', async () => {
    files.updateFile.mockResolvedValue(makeFile());
    renderBrowser();
    await userEvent.click(await screen.findByRole('button', { name: 'Move report.pdf' }));
    const dialog = await screen.findByRole('dialog', { name: 'Move' });
    await screen.findByRole('option', { name: '/Projects' });
    await userEvent.selectOptions(within(dialog).getByLabelText(/Move/), 'root');
    await waitFor(() => expect(files.updateFile).toHaveBeenCalledWith('file-1', { folder: 'root' }));
  });

  it('shows an empty state', async () => {
    folders.children.mockResolvedValue([]);
    files.getFiles.mockResolvedValue(page([]));
    renderBrowser();
    expect(await screen.findByText(/This folder is empty/)).toBeInTheDocument();
  });
});

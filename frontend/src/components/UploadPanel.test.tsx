import React from 'react';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useUploads } from '../upload/useUploads';
import { makeFile, renderWithClient } from '../test/utils';
import { UploadPanel } from './UploadPanel';

type Uploader = NonNullable<Parameters<typeof useUploads>[0]['uploader']>;

const Harness: React.FC<{ uploader: Uploader }> = ({ uploader }) => {
  const u = useUploads({ username: 'alice', chunkSize: 4, maxFileSize: 20, uploader });
  return (
    <UploadPanel
      items={u.items}
      maxFileSize={20}
      onFiles={(f) => u.add(f, 'root')}
      onPause={u.pause}
      onResume={u.resume}
      onCancel={u.cancel}
      onClearFinished={u.clearFinished}
    />
  );
};

const pick = async (...files: File[]) => userEvent.upload(screen.getByLabelText('Choose files'), files);

describe('UploadPanel + useUploads', () => {
  it('uploads picked files and shows them as done', async () => {
    const uploader = jest.fn(async ({ onProgress, file }) => {
      onProgress?.({ phase: 'uploading', done: file.size / 2, total: file.size, skippedChunks: 0 });
      return makeFile({ name: file.name });
    }) as unknown as Uploader;
    renderWithClient(<Harness uploader={uploader} />);
    await pick(new File(['hello'], 'a.txt'), new File(['world!'], 'b.txt'));
    await waitFor(() => expect(screen.getAllByTestId('upload-status').map((s) => s.textContent)).toEqual(['Uploaded', 'Uploaded']));
    expect(uploader).toHaveBeenCalledTimes(2);
    expect((uploader as jest.Mock).mock.calls[0][0]).toMatchObject({ folderId: 'root', chunkSize: 4, username: 'alice' });
    expect(screen.getByRole('progressbar', { name: 'a.txt progress' })).toHaveAttribute('aria-valuenow', '100');
  });

  it('rejects files over the limit without uploading', async () => {
    const uploader = jest.fn() as unknown as Uploader;
    renderWithClient(<Harness uploader={uploader} />);
    await pick(new File(['x'.repeat(21)], 'big.bin'));
    expect(await screen.findByRole('alert')).toHaveTextContent('larger than the upload limit');
    expect(uploader).not.toHaveBeenCalled();
  });

  it('pauses and resumes', async () => {
    let calls = 0;
    const uploader = jest.fn(({ signal, file }) => {
      calls += 1;
      if (calls === 1) {
        return new Promise((_, reject) =>
          signal.addEventListener('abort', () => reject(new DOMException('paused', 'AbortError'))),
        );
      }
      return Promise.resolve(makeFile({ name: file.name }));
    }) as unknown as Uploader;
    renderWithClient(<Harness uploader={uploader} />);
    await pick(new File(['data'], 'c.txt'));
    await userEvent.click(await screen.findByRole('button', { name: 'Pause c.txt' }));
    expect(await screen.findByText('Paused')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Resume c.txt' }));
    await waitFor(() => expect(screen.getByTestId('upload-status')).toHaveTextContent('Uploaded'));
    expect(uploader).toHaveBeenCalledTimes(2);
  });

  it('shows failures with a retry button', async () => {
    const uploader = jest
      .fn()
      .mockRejectedValueOnce({ isAxiosError: true, response: { status: 507, data: { detail: 'This would exceed your storage quota.' } } })
      .mockResolvedValue(makeFile()) as unknown as Uploader;
    renderWithClient(<Harness uploader={uploader} />);
    await pick(new File(['data'], 'd.txt'));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Resume d.txt' }));
    await waitFor(() => expect(screen.getByTestId('upload-status')).toHaveTextContent('Uploaded'));
  });

  it('accepts dropped files', async () => {
    const uploader = jest.fn(async ({ file }) => makeFile({ name: file.name })) as unknown as Uploader;
    renderWithClient(<Harness uploader={uploader} />);
    fireEvent.drop(screen.getByLabelText('File drop zone'), { dataTransfer: { files: [new File(['z'], 'dropped.txt')] } });
    await waitFor(() => expect(uploader).toHaveBeenCalledTimes(1));
  });
});

import React, { useState } from 'react';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { SearchFilters } from './SearchFilters';
import { fileService } from '../services/fileService';
import { DEFAULT_FILTERS, FileFilters } from '../types/file';
import { renderWithClient } from '../test/utils';

jest.mock('../services/fileService', () => ({
  ...jest.requireActual('../services/fileService'),
  fileService: { getFileTypes: jest.fn() },
}));
const mockedService = fileService as jest.Mocked<typeof fileService>;

// Holds the filter state like App does and exposes the latest value.
let latest: FileFilters;
const Harness: React.FC<{ initial?: FileFilters }> = ({ initial = DEFAULT_FILTERS }) => {
  const [filters, setFilters] = useState(initial);
  latest = filters;
  return <SearchFilters filters={filters} onChange={setFilters} />;
};

describe('SearchFilters', () => {
  beforeEach(() => {
    mockedService.getFileTypes.mockResolvedValue(['application/pdf', 'image/png']);
  });

  it('sets min and max size in bytes, rounded so both bounds stay inclusive', async () => {
    renderWithClient(<Harness />);
    await userEvent.type(screen.getByLabelText('Minimum size in KB'), '16');
    await userEvent.type(screen.getByLabelText('Maximum size in KB'), '32.5');
    expect(latest.min_size).toBe(16 * 1024);
    expect(latest.max_size).toBe(Math.floor(32.5 * 1024));

    await userEvent.clear(screen.getByLabelText('Minimum size in KB'));
    await userEvent.type(screen.getByLabelText('Minimum size in KB'), '0.1');
    expect(latest.min_size).toBe(103); // 102.4 bytes rounds up
  });

  it('allows min equal to max', async () => {
    renderWithClient(<Harness />);
    await userEvent.type(screen.getByLabelText('Minimum size in KB'), '16');
    await userEvent.type(screen.getByLabelText('Maximum size in KB'), '16');
    expect(latest.min_size).toBe(latest.max_size);
    expect(screen.queryByText(/larger than max/)).not.toBeInTheDocument();
  });

  it('flags a min larger than the max', async () => {
    renderWithClient(<Harness />);
    await userEvent.type(screen.getByLabelText('Minimum size in KB'), '50');
    await userEvent.type(screen.getByLabelText('Maximum size in KB'), '10');
    expect(screen.getByText('Min size is larger than max size.')).toBeInTheDocument();
  });

  it('explains an equal range that holds no whole byte', async () => {
    renderWithClient(<Harness />);
    await userEvent.type(screen.getByLabelText('Minimum size in KB'), '0.1');
    await userEvent.type(screen.getByLabelText('Maximum size in KB'), '0.1');
    expect(screen.getByText('No whole-byte file size fits this range.')).toBeInTheDocument();
  });

  it('clears a size bound when the input is emptied', async () => {
    renderWithClient(<Harness />);
    const min = screen.getByLabelText('Minimum size in KB');
    await userEvent.type(min, '5');
    await userEvent.clear(min);
    expect(latest.min_size).toBeUndefined();
  });

  it('updates the search text', async () => {
    renderWithClient(<Harness />);
    await userEvent.type(screen.getByLabelText('Search by filename'), 'invoice');
    expect(latest.search).toBe('invoice');
  });

  it('toggles file types from the API', async () => {
    renderWithClient(<Harness />);
    const pdf = await screen.findByRole('button', { name: 'application/pdf' });
    expect(pdf).toHaveAttribute('aria-pressed', 'false');

    await userEvent.click(pdf);
    expect(latest.file_type).toEqual(['application/pdf']);
    expect(pdf).toHaveAttribute('aria-pressed', 'true');

    await userEvent.click(screen.getByRole('button', { name: 'image/png' }));
    expect(latest.file_type).toEqual(['application/pdf', 'image/png']);
    await userEvent.click(pdf);
    expect(latest.file_type).toEqual(['image/png']);
  });

  it('shows a hint when there are no types yet', async () => {
    mockedService.getFileTypes.mockResolvedValue([]);
    renderWithClient(<Harness />);
    expect(await screen.findByText('Upload files to filter by type.')).toBeInTheDocument();
  });

  it('clamps future dates to today and flags a reversed range', async () => {
    renderWithClient(<Harness />);
    const before = screen.getByLabelText('Uploaded on or before');
    await userEvent.type(before, '2999-01-01');
    expect(latest.uploaded_before).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(latest.uploaded_before < '2999-01-01').toBe(true); // clamped to today

    await userEvent.clear(before);
    await userEvent.type(before, '2020-01-01');
    await userEvent.type(screen.getByLabelText('Uploaded on or after'), '2021-01-01');
    expect(screen.getByText('Start date is after end date.')).toBeInTheDocument();
  });

  it('changes ordering', async () => {
    renderWithClient(<Harness />);
    await userEvent.selectOptions(screen.getByLabelText('Sort by'), 'Largest first');
    expect(latest.ordering).toBe('-size');
  });

  it('clears every filter and empties the size inputs', async () => {
    renderWithClient(<Harness />);
    expect(screen.queryByText('Clear filters')).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Minimum size in KB'), '5');
    await userEvent.type(screen.getByLabelText('Search by filename'), 'x');

    await userEvent.click(screen.getByText('Clear filters'));
    expect(latest).toEqual(DEFAULT_FILTERS);
    await waitFor(() => expect(screen.getByLabelText('Minimum size in KB')).toHaveValue(null));
    expect(screen.queryByText('Clear filters')).not.toBeInTheDocument();
  });
});

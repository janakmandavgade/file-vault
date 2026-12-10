import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { FunnelIcon, MagnifyingGlassIcon, XMarkIcon } from '@heroicons/react/24/outline';
import { fileService } from '../services/fileService';
import { DEFAULT_FILTERS, FileFilters, FileOrdering } from '../types/file';
import { maxKbToBytes, minKbToBytes } from '../utils/format';

interface SearchFiltersProps {
  filters: FileFilters;
  onChange: (filters: FileFilters) => void;
}

const ORDERING_OPTIONS: { value: FileOrdering; label: string }[] = [
  { value: '-uploaded_at', label: 'Newest first' },
  { value: 'uploaded_at', label: 'Oldest first' },
  { value: '-size', label: 'Largest first' },
  { value: 'size', label: 'Smallest first' },
  { value: 'name', label: 'Name A–Z' },
  { value: '-name', label: 'Name Z–A' },
];

const inputClass =
  'block w-full min-w-0 rounded-md border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-primary-500 focus:outline-none focus:ring-1 focus:ring-primary-500';

// Local-time YYYY-MM-DD; toISOString() would use UTC and can be a day off.
const todayLocal = (): string => {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
};

export const SearchFilters: React.FC<SearchFiltersProps> = ({ filters, onChange }) => {
  // Size inputs keep raw text so partial input like "1." isn't rewritten while typing.
  const [minKb, setMinKb] = useState('');
  const [maxKb, setMaxKb] = useState('');

  const { data: fileTypes = [] } = useQuery({
    queryKey: ['file-types'],
    queryFn: fileService.getFileTypes,
  });

  useEffect(() => {
    if (filters.min_size === undefined) setMinKb('');
    if (filters.max_size === undefined) setMaxKb('');
  }, [filters.min_size, filters.max_size]);

  const update = (patch: Partial<FileFilters>) => onChange({ ...filters, ...patch });

  // Uploads can't be in the future. `max` only constrains the picker, so typed
  // dates are clamped too (ISO dates compare correctly as strings).
  const today = todayLocal();
  const clampToToday = (value: string) => (value && value > today ? today : value);

  const toggleType = (type: string) =>
    update({
      file_type: filters.file_type.includes(type)
        ? filters.file_type.filter((t) => t !== type)
        : [...filters.file_type, type],
    });

  const sizeInvalid =
    filters.min_size !== undefined && filters.max_size !== undefined && filters.min_size > filters.max_size;
  const dateInvalid =
    !!filters.uploaded_after && !!filters.uploaded_before && filters.uploaded_after > filters.uploaded_before;
  const hasActiveFilters = JSON.stringify(filters) !== JSON.stringify(DEFAULT_FILTERS);

  return (
    <div className="p-6 space-y-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center">
          <FunnelIcon className="h-6 w-6 text-primary-600 mr-2" />
          <h2 className="text-xl font-semibold text-gray-900">Search &amp; Filter</h2>
        </div>
        {hasActiveFilters && (
          <button
            onClick={() => onChange(DEFAULT_FILTERS)}
            className="inline-flex items-center text-sm text-gray-600 hover:text-gray-900"
          >
            <XMarkIcon className="h-4 w-4 mr-1" />
            Clear filters
          </button>
        )}
      </div>

      <div className="relative">
        <MagnifyingGlassIcon className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-gray-400" />
        <input
          type="search"
          value={filters.search}
          onChange={(e) => update({ search: e.target.value })}
          placeholder="Search all your files by name"
          maxLength={255}
          aria-label="Search by filename"
          className={`${inputClass} pl-9`}
        />
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <fieldset>
          <legend className="text-sm font-medium text-gray-700 mb-1">Size (KB)</legend>
          <div className="flex items-center space-x-2">
            <input
              type="number"
              min={0}
              value={minKb}
              onChange={(e) => {
                setMinKb(e.target.value);
                update({ min_size: minKbToBytes(e.target.value) });
              }}
              placeholder="Min"
              aria-label="Minimum size in KB"
              className={inputClass}
            />
            <span className="shrink-0 text-gray-500" aria-hidden="true">–</span>
            <input
              type="number"
              min={0}
              value={maxKb}
              onChange={(e) => {
                setMaxKb(e.target.value);
                update({ max_size: maxKbToBytes(e.target.value) });
              }}
              placeholder="Max"
              aria-label="Maximum size in KB"
              className={inputClass}
            />
          </div>
          {sizeInvalid && (
            <p className="mt-1 text-xs text-red-600">
              {/* Equal typed values can still round apart, e.g. 0.1–0.1 KB holds no whole byte. */}
              {parseFloat(minKb) > parseFloat(maxKb)
                ? 'Min size is larger than max size.'
                : 'No whole-byte file size fits this range.'}
            </p>
          )}
        </fieldset>

        <div>
          <label htmlFor="ordering" className="block text-sm font-medium text-gray-700 mb-1">
            Sort by
          </label>
          <select
            id="ordering"
            value={filters.ordering}
            onChange={(e) => update({ ordering: e.target.value as FileOrdering })}
            className={inputClass}
          >
            {ORDERING_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>

        <fieldset className="sm:col-span-2">
          <legend className="text-sm font-medium text-gray-700 mb-1">Uploaded between</legend>
          <div className="flex items-center space-x-2">
            <input
              type="date"
              value={filters.uploaded_after}
              max={filters.uploaded_before || today}
              onChange={(e) => update({ uploaded_after: clampToToday(e.target.value) })}
              aria-label="Uploaded on or after"
              className={inputClass}
            />
            <span className="shrink-0 text-gray-500" aria-hidden="true">–</span>
            <input
              type="date"
              value={filters.uploaded_before}
              min={filters.uploaded_after || undefined}
              max={today}
              onChange={(e) => update({ uploaded_before: clampToToday(e.target.value) })}
              aria-label="Uploaded on or before"
              className={inputClass}
            />
          </div>
          {dateInvalid && <p className="mt-1 text-xs text-red-600">Start date is after end date.</p>}
        </fieldset>
      </div>

      <fieldset>
        <legend className="text-sm font-medium text-gray-700 mb-2">File type</legend>
        <div className="flex flex-wrap gap-2 min-h-[1.625rem]">
          {fileTypes.length === 0 && (
            <p className="text-xs text-gray-500 self-center">Upload files to filter by type.</p>
          )}
          {fileTypes.map((type) => {
            const selected = filters.file_type.includes(type);
            return (
              <button
                key={type}
                type="button"
                onClick={() => toggleType(type)}
                aria-pressed={selected}
                className={`rounded-full border px-3 py-1 text-xs font-medium ${
                  selected
                    ? 'border-primary-600 bg-primary-50 text-primary-700'
                    : 'border-gray-300 bg-white text-gray-600 hover:bg-gray-50'
                }`}
              >
                {type}
              </button>
            );
          })}
        </div>
      </fieldset>
    </div>
  );
};

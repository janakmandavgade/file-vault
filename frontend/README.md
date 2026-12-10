# File Vault frontend

A React 18 + TypeScript single-page app. Django serves the production build through WhiteNoise. The root [README](../README.md) covers setup.

- `src/auth/`: `AuthContext` (session state; clears the query cache on sign-out; handles `session_replaced`) and the route guards.
- `src/pages/`: Login, Signup, and Drive (the main view).
- `src/upload/`:
  - `hashing.ts`: per-chunk SHA-256 with hash-wasm.
  - `chunkedUploader.ts`: the resumable protocol, with retries, parallel chunks and localStorage resume records.
  - `useUploads.ts`: the upload queue, with pause, resume and cancel.
- `src/components/`: FileBrowser (folders, files, breadcrumbs, rename/move/delete), UploadPanel, SearchFilters, StorageStats.
- `src/services/`: an axios instance (cookies, CSRF header, 401 handler) and the API wrappers.

```bash
npm install --legacy-peer-deps
npm start             # dev server on :3000, proxies /api to :8000
npm test              # Jest unit tests
npx playwright test   # e2e against a fresh Docker stack on :8800
```

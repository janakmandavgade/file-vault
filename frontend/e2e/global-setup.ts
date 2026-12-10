import { API_URL, APP_URL, compose, dockerRunning, portFree, PORT, PROJECT, waitForUrl, writeEnvFile } from './docker';

/** Start a fresh Docker stack (empty vault) before the tests run. */
export default async function globalSetup() {
  if (process.env.E2E_SKIP_DOCKER) return; // test an already-running stack at E2E_BASE_URL

  if (!dockerRunning()) throw new Error('Docker daemon is not running. Start Docker and retry.');
  writeEnvFile();
  compose('down -v --remove-orphans');
  if (!(await portFree(PORT))) {
    throw new Error(`Port ${PORT} is in use. Free it or set E2E_PORT before running the '${PROJECT}' tests.`);
  }
  compose('up -d --build');
  await waitForUrl(`${API_URL}/health/`, 600_000);
  await waitForUrl(APP_URL, 60_000);
}

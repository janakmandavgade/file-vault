import { execSync } from 'child_process';
import crypto from 'crypto';
import fs from 'fs';
import net from 'net';
import os from 'os';
import path from 'path';

// Separate compose project and port: its own containers and volumes, so
// cleanup never touches the regular stack's data.
export const PROJECT = 'filevault-e2e';
export const PORT = Number(process.env.E2E_PORT ?? 8800);
export const APP_URL = process.env.E2E_BASE_URL ?? `http://localhost:${PORT}`;
export const API_URL = `${APP_URL}/api`;
// Small chunks so modest test files span many chunks (resume tests).
export const E2E_CHUNK_SIZE = 64 * 1024;

const REPO_ROOT = path.resolve(__dirname, '..', '..');
const ENV_FILE = path.join(os.tmpdir(), `${PROJECT}.env`);

const secret = (bytes = 24) => crypto.randomBytes(bytes).toString('hex');

/** Throwaway secrets and test-friendly limits for the e2e stack. */
export const writeEnvFile = () => {
  const lines = [
    `DJANGO_SECRET_KEY=${secret(32)}`,
    `FILE_ENCRYPTION_KEY=${crypto.randomBytes(32).toString('base64')}`,
    `POSTGRES_PASSWORD=${secret()}`,
    `VAULT_OWNER_PASSWORD=${secret()}`,
    `VAULT_APP_PASSWORD=${secret()}`,
    `REDIS_PASSWORD=${secret()}`,
    `APP_BIND=127.0.0.1`,
    `APP_PORT=${PORT}`,
    `CHUNK_SIZE=${E2E_CHUNK_SIZE}`,
    `MAX_FILE_SIZE=${50 * 1024 * 1024}`,
    `THROTTLE_LOGIN_IP=1000/min`,
    `THROTTLE_LOGIN_USER=1000/min`,
    `THROTTLE_SIGNUP_IP=1000/min`,
  ];
  fs.writeFileSync(ENV_FILE, lines.join('\n') + '\n', { mode: 0o600 });
};

export const compose = (args: string) =>
  execSync(`docker compose -p ${PROJECT} --env-file "${ENV_FILE}" ${args}`, { cwd: REPO_ROOT, stdio: 'inherit' });

export const dockerRunning = (): boolean => {
  try {
    execSync('docker info', { stdio: 'ignore' });
    return true;
  } catch {
    return false;
  }
};

export const portFree = (port: number): Promise<boolean> =>
  new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.once('listening', () => server.close(() => resolve(true)));
    server.listen(port, '127.0.0.1');
  });

export async function waitForUrl(url: string, timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

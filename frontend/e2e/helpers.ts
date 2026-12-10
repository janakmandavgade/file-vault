import crypto from 'crypto';
import fs from 'fs';
import os from 'os';
import path from 'path';
import { Browser, expect, Locator, Page } from '@playwright/test';

export const PASSWORD = 'e2e-password-123';

/** Unique per run so tests never collide with leftovers. */
export const uniqueName = (prefix: string) => `${prefix}${crypto.randomBytes(3).toString('hex')}`;

export async function signup(page: Page, username: string, password = PASSWORD) {
  await page.goto('/signup');
  await page.getByLabel('Username').fill(username);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByLabel('Confirm password').fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByTestId('current-user')).toHaveText(username);
}

export async function login(page: Page, username: string, password = PASSWORD) {
  await page.goto('/login');
  await page.getByLabel('Username').fill(username);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByTestId('current-user')).toHaveText(username);
}

/** A new browser context (separate cookies = separate device) signed up as a new user. */
export async function newUser(browser: Browser, prefix = 'user') {
  const context = await browser.newContext();
  const page = await context.newPage();
  const username = uniqueName(prefix);
  await signup(page, username);
  return { context, page, username };
}

/** Write bytes to a real temp file (keeps a stable lastModified for resume). */
export function tempFile(name: string, data: Buffer): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'vault-e2e-'));
  const file = path.join(dir, name);
  fs.writeFileSync(file, data);
  return file;
}

export const randomBytes = (n: number) => crypto.randomBytes(n);

export async function uploadFiles(page: Page, files: string[] | { name: string; mimeType: string; buffer: Buffer }[]) {
  await page.locator('#file-upload').setInputFiles(files as never);
}

export const uploadItem = (page: Page, name: string): Locator =>
  page.getByTestId('upload-item').filter({ hasText: name });

export async function expectUploaded(page: Page, name: string) {
  await expect(uploadItem(page, name).getByTestId('upload-status')).toHaveText('Uploaded', { timeout: 60_000 });
}

export const fileRow = (page: Page, name: string): Locator => page.getByTestId('file-row').filter({ hasText: name });
export const folderRow = (page: Page, name: string): Locator => page.getByTestId('folder-row').filter({ hasText: name });

export async function downloadBytes(page: Page, name: string): Promise<Buffer> {
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: `Download ${name}` }).click(),
  ]);
  const file = await download.path();
  return fs.readFileSync(file as string);
}

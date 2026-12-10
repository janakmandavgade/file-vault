import { expect, test } from '@playwright/test';
import { E2E_CHUNK_SIZE } from './docker';
import { downloadBytes, expectUploaded, fileRow, randomBytes, signup, tempFile, uniqueName, uploadItem } from './helpers';

test('a paused upload resumes after a page reload, sending only missing chunks', async ({ page }) => {
  await signup(page, uniqueName('resume'));
  const chunks = 24;
  const data = randomBytes(chunks * E2E_CHUNK_SIZE - 100);
  const path = tempFile('resumable.bin', data);

  // Slow each chunk down so there is time to pause mid-upload.
  let firstRunPuts = 0;
  await page.route('**/api/uploads/*/chunks/*/', async (route) => {
    firstRunPuts += 1;
    await new Promise((r) => setTimeout(r, 250));
    // Pausing aborts in-flight requests; those can't be continued.
    await route.continue().catch(() => undefined);
  });
  await page.locator('#file-upload').setInputFiles(path);
  await expect(uploadItem(page, 'resumable.bin').getByTestId('upload-status')).toHaveText('Uploading…');
  await expect.poll(() => firstRunPuts).toBeGreaterThanOrEqual(4);
  await page.getByRole('button', { name: 'Pause resumable.bin' }).click();
  await expect(uploadItem(page, 'resumable.bin').getByTestId('upload-status')).toHaveText('Paused');
  await page.unroute('**/api/uploads/*/chunks/*/');

  // "Close the tab": reload, then pick the same file again.
  await page.reload();
  let secondRunPuts = 0;
  page.on('request', (req) => {
    if (req.method() === 'PUT' && /\/api\/uploads\/.+\/chunks\//.test(req.url())) secondRunPuts += 1;
  });
  await page.locator('#file-upload').setInputFiles(path);
  await expectUploaded(page, 'resumable.bin');
  expect(secondRunPuts).toBeGreaterThan(0);
  expect(secondRunPuts).toBeLessThan(chunks);
  await expect(fileRow(page, 'resumable.bin')).toBeVisible();
  expect(await downloadBytes(page, 'resumable.bin')).toEqual(data);
});

test('uploading the same content again sends no chunks', async ({ page }) => {
  await signup(page, uniqueName('dedup'));
  const data = randomBytes(5 * E2E_CHUNK_SIZE);
  await page.locator('#file-upload').setInputFiles({ name: 'first.bin', mimeType: 'application/octet-stream', buffer: data });
  await expectUploaded(page, 'first.bin');
  let puts = 0;
  page.on('request', (req) => {
    if (req.method() === 'PUT') puts += 1;
  });
  await page.locator('#file-upload').setInputFiles({ name: 'second.bin', mimeType: 'application/octet-stream', buffer: data });
  await expectUploaded(page, 'second.bin');
  expect(puts).toBe(0);
  expect(await downloadBytes(page, 'second.bin')).toEqual(data);
});

import { expect, test } from '@playwright/test';
import {
  downloadBytes, expectUploaded, fileRow, folderRow, randomBytes, signup, uniqueName, uploadFiles,
} from './helpers';

test.describe('files and folders', () => {
  test.beforeEach(async ({ page }) => {
    await signup(page, uniqueName('files'));
  });

  test('upload several files, download them byte-for-byte', async ({ page }) => {
    const small = Buffer.from('hello vault\n');
    const big = randomBytes(700 * 1024); // ~11 chunks of 64 KiB in the e2e stack
    await uploadFiles(page, [
      { name: 'hello.txt', mimeType: 'text/plain', buffer: small },
      { name: 'big.bin', mimeType: 'application/octet-stream', buffer: big },
    ]);
    await expectUploaded(page, 'hello.txt');
    await expectUploaded(page, 'big.bin');
    await expect(fileRow(page, 'hello.txt')).toBeVisible();
    await expect(fileRow(page, 'big.bin')).toBeVisible();
    expect(await downloadBytes(page, 'hello.txt')).toEqual(small);
    expect(await downloadBytes(page, 'big.bin')).toEqual(big);
    await expect(page.getByTestId('quota-text')).toContainText('of 500.00 MB used');
  });

  test('same name in a folder gets a numbered copy', async ({ page }) => {
    await uploadFiles(page, [{ name: 'dup.txt', mimeType: 'text/plain', buffer: Buffer.from('one') }]);
    await expectUploaded(page, 'dup.txt');
    await page.getByRole('button', { name: 'Clear finished' }).click();
    await uploadFiles(page, [{ name: 'dup.txt', mimeType: 'text/plain', buffer: Buffer.from('two') }]);
    await expectUploaded(page, 'dup.txt');
    await expect(fileRow(page, 'dup (2).txt')).toBeVisible();
  });

  test('folders: create, upload into, navigate, rename, move, delete', async ({ page }) => {
    await page.getByRole('button', { name: 'New folder' }).click();
    await page.getByLabel('Folder name').fill('Projects');
    await page.getByRole('button', { name: 'Create' }).click();
    await folderRow(page, 'Projects').getByRole('link', { name: 'Projects' }).click();
    await expect(page).toHaveURL(/\/f\//);
    await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toContainText('Projects');

    await uploadFiles(page, [{ name: 'plan.md', mimeType: 'text/markdown', buffer: Buffer.from('# plan') }]);
    await expectUploaded(page, 'plan.md');
    await expect(fileRow(page, 'plan.md')).toBeVisible();

    page.once('dialog', (d) => d.accept('roadmap.md'));
    await page.getByRole('button', { name: 'Rename plan.md' }).click();
    await expect(fileRow(page, 'roadmap.md')).toBeVisible();

    await page.getByRole('button', { name: 'Move roadmap.md' }).click();
    await page.getByRole('dialog', { name: 'Move' }).getByRole('combobox').selectOption({ label: '/ (My files)' });
    await expect(fileRow(page, 'roadmap.md')).toHaveCount(0);

    await page.getByRole('link', { name: 'My files' }).click();
    await expect(fileRow(page, 'roadmap.md')).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await page.getByRole('button', { name: 'Delete Projects' }).click();
    await expect(folderRow(page, 'Projects')).toHaveCount(0);
  });

  test('search covers every folder; delete frees quota', async ({ page }) => {
    await page.getByRole('button', { name: 'New folder' }).click();
    await page.getByLabel('Folder name').fill('Deep');
    await page.getByRole('button', { name: 'Create' }).click();
    await folderRow(page, 'Deep').getByRole('link').click();
    await uploadFiles(page, [{ name: 'needle-report.txt', mimeType: 'text/plain', buffer: randomBytes(2048) }]);
    await expectUploaded(page, 'needle-report.txt');
    await page.getByRole('link', { name: 'My files' }).click();
    await page.getByLabel('Search by filename').fill('needle');
    await expect(page.getByRole('heading', { name: 'Search results' })).toBeVisible();
    await expect(fileRow(page, 'needle-report.txt')).toBeVisible();

    page.once('dialog', (d) => d.accept());
    await fileRow(page, 'needle-report.txt').getByRole('button', { name: /Delete/ }).click();
    await expect(fileRow(page, 'needle-report.txt')).toHaveCount(0);
    await expect(page.getByTestId('quota-text')).toContainText('0 B of');
  });
});

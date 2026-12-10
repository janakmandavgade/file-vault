import { expect, test } from '@playwright/test';
import { downloadBytes, expectUploaded, fileRow, newUser, randomBytes, uploadFiles } from './helpers';

test.describe('several users at once', () => {
  test('each user sees only their own files, even with identical content', async ({ browser }) => {
    const shared = randomBytes(300 * 1024);
    const alice = await newUser(browser, 'alice');
    const bob = await newUser(browser, 'bob');

    await Promise.all([
      uploadFiles(alice.page, [{ name: 'alice-only.bin', mimeType: 'application/octet-stream', buffer: randomBytes(4096) }]),
      uploadFiles(bob.page, [{ name: 'same-content.bin', mimeType: 'application/octet-stream', buffer: shared }]),
    ]);
    await Promise.all([expectUploaded(alice.page, 'alice-only.bin'), expectUploaded(bob.page, 'same-content.bin')]);
    await uploadFiles(alice.page, [{ name: 'same-content.bin', mimeType: 'application/octet-stream', buffer: shared }]);
    await expectUploaded(alice.page, 'same-content.bin');

    await expect(fileRow(alice.page, 'alice-only.bin')).toBeVisible();
    await expect(fileRow(bob.page, 'same-content.bin')).toBeVisible();
    await bob.page.reload();
    await expect(fileRow(bob.page, 'alice-only.bin')).toHaveCount(0);
    expect(await downloadBytes(bob.page, 'same-content.bin')).toEqual(shared);
    expect(await downloadBytes(alice.page, 'same-content.bin')).toEqual(shared);

    // Bob cannot fetch Alice's file by id.
    const aliceFiles = await (await alice.page.request.get('/api/files/')).json();
    const target = aliceFiles.results.find((f: { name: string }) => f.name === 'alice-only.bin');
    expect((await bob.page.request.get(target.download_url)).status()).toBe(404);
    expect((await bob.page.request.delete(`/api/files/${target.id}/`, {
      headers: { 'X-CSRFToken': (await bob.context.cookies()).find((c) => c.name === 'csrftoken')?.value ?? '' },
    })).status()).toBe(404);
  });

  test('five users upload at the same time', async ({ browser }) => {
    const users = await Promise.all(Array.from({ length: 5 }, (_, i) => newUser(browser, `crowd${i}`)));
    const payloads = users.map(() => randomBytes(256 * 1024));
    await Promise.all(users.map((u, i) => uploadFiles(u.page, [{ name: `mine-${i}.bin`, mimeType: 'application/octet-stream', buffer: payloads[i] }])));
    await Promise.all(users.map((u, i) => expectUploaded(u.page, `mine-${i}.bin`)));
    for (const [i, u] of users.entries()) {
      await u.page.reload();
      const rows = u.page.getByTestId('file-row');
      await expect(rows).toHaveCount(1);
      await expect(rows).toContainText(`mine-${i}.bin`);
      expect(await downloadBytes(u.page, `mine-${i}.bin`)).toEqual(payloads[i]);
    }
  });
});

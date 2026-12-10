import { expect, test } from '@playwright/test';
import { login, PASSWORD, signup, uniqueName } from './helpers';

test.describe('authentication', () => {
  test('signed-out visitors are sent to the login page', async ({ page }) => {
    await page.goto('/');
    await expect(page).toHaveURL(/\/login$/);
    await expect(page.getByRole('heading', { name: 'Sign in to your vault' })).toBeVisible();
    const api = await page.request.get('/api/files/');
    expect(api.status()).toBe(401);
  });

  test('sign up, sign out, sign back in', async ({ page }) => {
    const username = uniqueName('alice');
    await signup(page, username);
    await expect(page.getByText('This folder is empty')).toBeVisible();
    await page.getByRole('button', { name: 'Sign out' }).click();
    await expect(page).toHaveURL(/\/login$/);
    await login(page, username);
  });

  test('wrong password is rejected', async ({ page }) => {
    const username = uniqueName('bob');
    await signup(page, username);
    await page.getByRole('button', { name: 'Sign out' }).click();
    await page.getByLabel('Username').fill(username);
    await page.getByLabel('Password').fill('not-the-password');
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByRole('alert')).toHaveText('Wrong username or password.');
  });

  test('signup validates and reports taken usernames', async ({ page }) => {
    const username = uniqueName('carol');
    await signup(page, username);
    await page.getByRole('button', { name: 'Sign out' }).click();
    await page.goto('/signup');
    await page.getByLabel('Username').fill(username.toUpperCase());
    await page.getByLabel('Password', { exact: true }).fill(PASSWORD);
    await page.getByLabel('Confirm password').fill(PASSWORD);
    await page.getByRole('button', { name: 'Create account' }).click();
    await expect(page.getByText('That username is taken.')).toBeVisible();
  });

  test('newest login wins: the other device is signed out', async ({ browser }) => {
    const username = uniqueName('dave');
    const laptop = await (await browser.newContext()).newPage();
    await signup(laptop, username);
    const phone = await (await browser.newContext()).newPage();
    await login(phone, username);
    // The laptop's next API call is refused; it lands on the login page with a reason.
    await laptop.reload();
    await expect(laptop).toHaveURL(/\/login$/);
    await expect(laptop.getByRole('status')).toContainText('You signed in on another device');
    // The phone keeps working.
    await phone.reload();
    await expect(phone.getByTestId('current-user')).toHaveText(username);
  });
});

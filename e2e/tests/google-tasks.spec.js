const { test, expect } = require('@playwright/test');
const { loginAs, TEST_EMAIL } = require('../helpers/auth');
async function setup(page, status) {
  await loginAs(page);
  await page.route('**/settings/jira', r => r.fulfill({ json: { configured: false } }));
  await page.route('**/api/google-tasks', r => r.fulfill({ json: status }));
  await page.goto('/settings');
}
test('Tasks connect starts official Google flow', async ({ page }) => {
  await page.route('**/auth/tasks/connect', r => r.fulfill({ json: { url: 'https://accounts.google.com/test-tasks-consent' } }));
  await page.route('https://accounts.google.com/**', r => r.fulfill({ body: 'Google consent' }));
  await setup(page, { connected: false });
  await expect(page.locator('#google-tasks-status')).toContainText('연결하면');
  await page.locator('#google-tasks-connect').click();
  await expect(page).toHaveURL('https://accounts.google.com/test-tasks-consent');
});
test('Tasks status shows verified account and actual count', async ({ page }) => {
  await setup(page, { connected: true, email: TEST_EMAIL, last_count: 12, last_synced_at: '2026-11-14T11:00:00Z' });
  await expect(page.locator('#google-tasks-status')).toContainText(TEST_EMAIL);
  await expect(page.locator('#google-tasks-status')).toContainText('미완료 12개');
  await expect(page.locator('#google-tasks-disconnect')).toBeVisible();
});
test('Tasks auth error prompts reconnection instead of reporting zero tasks', async ({ page }) => {
  await setup(page, { connected: true, email: TEST_EMAIL, last_error: 'RECONNECT_REQUIRED', last_synced_at: null });
  await expect(page.locator('#google-tasks-status')).toContainText('다시 연결해주세요');
  await expect(page.locator('#google-tasks-status')).not.toContainText('미완료 0개');
});

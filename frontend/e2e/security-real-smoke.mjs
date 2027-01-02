import { chromium } from '@playwright/test';

const frontend = process.env.ISOLATED_FRONTEND_ORIGIN;
const api = process.env.ISOLATED_API_ORIGIN;
const runId = process.env.ISOLATED_RUN_ID;
if (!frontend || !api || !/^[0-9a-f]{32}$/.test(runId || '')) throw new Error('Missing browser isolation configuration');
const ui = new URL(frontend);
const backend = new URL(api);
if (ui.origin !== frontend || backend.origin !== api || ui.hostname !== '127.0.0.1' ||
    backend.hostname !== 'localhost' || ui.protocol !== 'http:' || backend.protocol !== 'http:' ||
    ui.port !== '5175' || !backend.port || ['8000', '5432', '5173'].includes(backend.port) || ui.port === backend.port) {
  throw new Error('Unsafe browser isolation configuration');
}
const response = await fetch(frontend + '/src/api/axios.ts', { redirect: 'error' });
const source = await response.text();
if (!response.ok || !source.includes(runId) || !source.includes(api)) throw new Error('Isolated frontend identity or API configuration mismatch');
const browser = await chromium.launch({ headless: true });
try {
  const page = await browser.newPage({ serviceWorkers: 'block' });
  await page.route('**/*', async route => {
    const origin = new URL(route.request().url()).origin;
    if (origin !== frontend && origin !== api) return route.abort('blockedbyclient');
    return route.continue();
  });
  await page.routeWebSocket('**/*', socket => socket.close());
  await page.addInitScript(token => localStorage.setItem('access_token', token), process.env.SMOKE_TOKEN);
  await page.goto(frontend + '/projects');
  await page.getByText('Browser project').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  await page.getByLabel('Or paste source').fill('eval(user_input)');
  await page.getByRole('button', { name: 'Start scan' }).click();
  await page.getByText('PY-EXEC').waitFor();
  for (const kind of ['Markdown', 'PDF']) {
    const event = page.waitForEvent('download');
    await page.getByRole('button', { name: kind, exact: true }).click();
    const download = await event;
    if (!download.suggestedFilename().endsWith(kind === 'PDF' ? '.pdf' : '.md')) throw new Error('Bad report filename');
  }
  await page.getByRole('button', { name: 'Create remediation task' }).click();
  await page.getByRole('button', { name: /Task #/ }).waitFor();
  await page.getByLabel('Or paste source').fill('eval(updated_input)');
  await page.getByRole('button', { name: 'Rescan selected report' }).click();
  await page.getByText('Rescan comparison', { exact: false }).waitFor();
  await page.getByRole('button', { name: 'AI assistance' }).click();
  await page.getByRole('alert').getByText('The service is currently unavailable.').waitFor();
  console.log('Real API browser smoke passed: scan, findings, exports, task, rescan, disabled AI.');
} finally {
  await browser.close();
}

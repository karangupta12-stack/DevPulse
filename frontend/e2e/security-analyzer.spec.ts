import { expect, test } from '@playwright/test';
import { spawnSync } from 'node:child_process';
import { verifiedOrigins } from './isolated-fixture';

test.use({ serviceWorkers: 'block' });

test.beforeEach(async ({ page }) => { await page.routeWebSocket('**/*', socket => socket.close()); });

test('rejects development API before browser authentication', () => {
  expect(() => verifiedOrigins({ ISOLATED_FRONTEND_ORIGIN: 'http://127.0.0.1:5175', ISOLATED_API_ORIGIN: 'http://localhost:8000', ISOLATED_RUN_ID: 'a'.repeat(32) })).toThrow('unsafe');
  expect(() => verifiedOrigins({})).toThrow('missing');
  const result = spawnSync(process.execPath, ['e2e/security-real-smoke.mjs'], { encoding: 'utf8', env: { ...process.env, ISOLATED_FRONTEND_ORIGIN: 'http://127.0.0.1:5175', ISOLATED_API_ORIGIN: 'http://localhost:8000', ISOLATED_RUN_ID: 'a'.repeat(32), SMOKE_TOKEN: 'invalid-test-token' } });
  expect(result.status).not.toBe(0);
  expect(result.stderr).toContain('Unsafe browser isolation configuration');
});

test('security scans support languages, reports, consent and access errors', async ({ page }) => {
  const finding = { id: 'finding', rule_id: 'JAVA-SECRET', category: 'Hardcoded secrets', severity: 'HIGH', confidence: 'MEDIUM', cwe: 'CWE-798', owasp: 'A07:2021', line_number: 1, snippet: '<img src=x onerror=alert(1)>', explanation: 'Review this issue.', fix: 'Use a secret manager.', task: null };
  const scan = { id: 'scan', language: 'java', created_at: '2026-01-01T00:00:00Z', finding_count: 1, truncated: false, findings: [finding], comparison: null };
  let aiEnabled = false;
  let linked = false;
  let scanStatus = 201;
  let delayScan = false;
  let scanPosts = 0;
  let aiStatus = 200;
  let aiCalls = 0;
  let taskCalls = 0;
  let confirmCalls = 0;
  let revoked = false;
  await page.addInitScript(() => localStorage.setItem('access_token', 'test-token'));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === 'http://127.0.0.1:5174') return route.continue();
    if (url.origin !== 'http://127.0.0.1:59999') return route.abort('blockedbyclient');
    const path = url.pathname;
    const json = (value: unknown, status = 200) => route.fulfill({ status, json: value, headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' } });
    if (route.request().method() === 'OPTIONS') return json({});
    if (path === '/api/me/') return json({ id: 'user', name: 'Test', email: 'test@example.test' });
    if (path === '/api/workspaces/') return json([{ id: 'workspace', owner: 'user', name: 'Workspace' }]);
    if (path === '/api/workspaces/workspace/projects/') return json([{ id: 'project', workspace: 'workspace', name: 'Project Alpha', description: '', created_at: '2026-01-01T00:00:00Z' }]);
    if (path.includes('/security-scans/')) {
      if (revoked) return json({ detail: 'Not found.' }, 404);
      if (path.endsWith('/ai/preview/')) return aiEnabled ? json({ provider: 'groq', model: 'fixture', instructions: 'Review this request', data: { snippet: '[redacted]' }, preview_token: 'preview' }) : json({ detail: 'Disabled' }, 503);
      if (path.endsWith('/ai/')) { aiCalls++; await new Promise(resolve => setTimeout(resolve, 250)); return aiStatus === 200 ? json({ advisory: true, suggestion: { explanation: '<script>alert(1)</script>', impact: 'Potential impact.', remediation: 'Mitigate.', fix: 'Use safe input.', example: '' } }) : json({ detail: 'Expired' }, aiStatus); }
      if (path.endsWith('/task/')) { taskCalls++; await new Promise(resolve => setTimeout(resolve, 250)); linked = true; return json({ id: 'task', number: 1, status: 'TODO' }, 201); }
      if (path.endsWith('/rescan/')) return json({ ...scan, id: 'newscan', previous_scan_id: 'scan', comparison: { status: 'complete', candidates: [{ previous: 'oldfinding', current: 'finding' }], new: [], no_longer_detected: ['previous-id'] } }, 201);
      if (path.includes('/confirm/')) { confirmCalls++; await new Promise(resolve => setTimeout(resolve, 250)); return json({ id: 'task', number: 1, status: 'TODO' }); }
      if (path.includes('/export/')) return route.fulfill({ status: 200, body: '# Report', headers: { 'Access-Control-Allow-Origin': '*' } });
      if (route.request().method() === 'POST') { scanPosts++; if (delayScan) await new Promise(resolve => setTimeout(resolve, 400)); if (scanStatus === 0) return route.abort(); return scanStatus === 201 ? json(scan, 201) : json({ detail: 'Rejected' }, scanStatus); }
      if (path.endsWith('/scan/') || path.endsWith('/newscan/')) return json({ ...scan, findings: [{ ...finding, task: linked ? { id: 'task', number: 1, status: 'TODO' } : null }] });
      return json({ count: 0, page: 1, page_size: 10, results: [] });
    }
    return json([]);
  });
  await page.goto('http://127.0.0.1:5174/projects');
  await expect(page.getByText('Project Alpha')).toBeVisible({ timeout: 10000 });
  await page.getByText('Project Alpha').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  await expect(page.getByText('Security Analyzer')).toBeVisible();
  const language = page.getByLabel('Language');
  for (const item of ['python', 'javascript', 'jsx', 'typescript', 'tsx', 'java']) {
    await language.selectOption(item);
    await expect(language).toHaveValue(item);
  }
  for (const [item, extension] of [['python','py'], ['javascript','js'], ['jsx','jsx'], ['typescript','ts'], ['tsx','tsx'], ['java','java']]) {
    await language.selectOption(item);
    await page.getByLabel('Single file').setInputFiles({ name: 'sample.' + extension, mimeType: 'text/plain', buffer: Buffer.from('sample source') });
    await page.getByRole('button', { name: 'Start scan' }).click();
    await expect(page.getByText('JAVA-SECRET')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Start scan' })).toBeEnabled();
  }
  for (const item of ['python', 'javascript', 'jsx', 'typescript', 'tsx', 'java']) {
    await language.selectOption(item);
    await page.getByLabel('Or paste source').fill('source for ' + item);
    await page.getByRole('button', { name: 'Start scan' }).click();
    await expect(page.getByRole('button', { name: 'Start scan' })).toBeEnabled();
  }
  await page.getByLabel('Or paste source').fill('x'.repeat(200 * 1024 + 1));
  await page.getByRole('button', { name: 'Start scan' }).click();
  await expect(page.getByRole('alert')).toContainText('200 KiB');
  await page.getByLabel('Single file').setInputFiles({ name: 'wrong.py', mimeType: 'text/plain', buffer: Buffer.from('source') });
  await page.getByRole('button', { name: 'Start scan' }).click();
  await expect(page.getByRole('alert')).toContainText('extension');
  await page.getByRole('button', { name: 'Clear file' }).click();
  for (const [status, text] of [[400, 'Invalid'], [409, 'Conflict'], [429, 'Rate limit']] as const) {
    scanStatus = status;
    await page.getByLabel('Or paste source').fill('invalid');
    await page.getByRole('button', { name: 'Start scan' }).click();
    await expect(page.getByRole('alert')).toContainText(text);
  }
  scanStatus = 0;
  await page.getByRole('button', { name: 'Start scan' }).click();
  await expect(page.getByRole('alert')).toContainText('request failed');
  scanStatus = 201;
  const before = scanPosts;
  delayScan = true;
  await page.getByLabel('Or paste source').fill('duplicate submission');
  await page.getByRole('button', { name: 'Start scan' }).evaluate(button => { (button as HTMLButtonElement).click(); (button as HTMLButtonElement).click(); });
  await expect(page.getByRole('button', { name: 'Start scan' })).toBeEnabled();
  expect(scanPosts - before).toBe(1);
  delayScan = false;
  await page.getByLabel('Or paste source').fill('class T {}');
  await page.getByRole('button', { name: 'Start scan' }).click();
  await expect(page.getByText('JAVA-SECRET')).toBeVisible();
  await expect(page.getByText('<img src=x onerror=alert(1)>')).toBeVisible();
  await expect(page.locator('article pre img')).toHaveCount(0);
  await page.getByLabel('Severity filter').selectOption('LOW');
  await expect(page.getByText('JAVA-SECRET')).toHaveCount(0);
  await page.getByLabel('Severity filter').selectOption('ALL');
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Markdown' }).click();
  expect((await download).suggestedFilename()).toBe('security-report-scan.md');
  const pdf = page.waitForEvent('download');
  await page.getByRole('button', { name: 'PDF' }).click();
  expect((await pdf).suggestedFilename()).toBe('security-report-scan.pdf');
  await page.getByRole('button', { name: 'AI assistance' }).click();
  await expect(page.getByRole('alert')).toContainText('unavailable');
  aiEnabled = true;
  await page.getByRole('button', { name: 'AI assistance' }).click();
  await expect(page.getByText('Review provider request', { exact: false })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Generate advisory' })).toBeDisabled();
  await page.getByRole('checkbox', { name: /I approve sending/ }).check();
  aiStatus = 400;
  await page.getByRole('button', { name: 'Generate advisory' }).click();
  await expect(page.getByRole('alert')).toContainText('Consent expired');
  aiStatus = 200;
  await page.getByRole('button', { name: 'AI assistance' }).click();
  await page.getByRole('checkbox', { name: /I approve sending/ }).check();
  await page.getByRole('button', { name: 'Generate advisory' }).evaluate(button => { (button as HTMLButtonElement).click(); (button as HTMLButtonElement).click(); });
  await expect(page.getByText('AI advisory · review before use')).toBeVisible();
  expect(aiCalls).toBe(2);
  await expect(page.getByText('<script>alert(1)</script>')).toBeVisible();
  await expect(page.locator('article script')).toHaveCount(0);
  await page.getByRole('button', { name: 'Create remediation task' }).evaluate(button => { (button as HTMLButtonElement).click(); (button as HTMLButtonElement).click(); });
  await expect(page.getByRole('button', { name: /Task #1/ })).toBeVisible();
  expect(taskCalls).toBe(1);
  await page.getByLabel('Or paste source').fill('updated source');
  await page.getByRole('button', { name: 'Rescan selected report' }).click();
  await expect(page.getByText('Rescan comparison', { exact: false })).toBeVisible();
  page.on('dialog', dialog => dialog.accept());
  await page.getByRole('button', { name: 'Confirm previous remediation' }).evaluate(button => { (button as HTMLButtonElement).click(); (button as HTMLButtonElement).click(); });
  await expect(page.getByRole('button', { name: /Task #1/ })).toBeVisible();
  expect(confirmCalls).toBe(1);
  await page.screenshot({ path: '../.test-runs/security-analyzer.png', fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByText('Security Analyzer')).toBeVisible();
  await page.screenshot({ path: '../.test-runs/security-analyzer-mobile.png', fullPage: true });
  await page.getByLabel('Or paste source').fill('sensitive local draft');
  revoked = true;
  await page.getByRole('button', { name: 'AI assistance' }).click();
  await expect(page.getByRole('alert')).toContainText('Access denied');
  await expect(page.getByText('sensitive local draft')).toHaveCount(0);
  await expect(page.getByLabel('Or paste source')).toHaveCount(0);
  await expect(page.getByText('JAVA-SECRET')).toHaveCount(0);
});

test('revoked project access clears the security view', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('access_token', 'test-token'));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === 'http://127.0.0.1:5174') return route.continue();
    if (url.origin !== 'http://127.0.0.1:59999') return route.abort('blockedbyclient');
    const path = url.pathname;
    const json = (value: unknown, status = 200) => route.fulfill({ status, json: value, headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' } });
    if (route.request().method() === 'OPTIONS') return json({});
    if (path === '/api/me/') return json({ id: 'user', name: 'Test', email: 'test@example.test' });
    if (path === '/api/workspaces/') return json([{ id: 'workspace', owner: 'user', name: 'Workspace' }]);
    if (path === '/api/workspaces/workspace/projects/') return json([{ id: 'project', workspace: 'workspace', name: 'Project Alpha', description: '', created_at: '2026-01-01T00:00:00Z' }]);
    if (path.includes('/security-scans/')) return json({ detail: 'Not found.' }, 404);
    return json([]);
  });
  await page.goto('http://127.0.0.1:5174/projects');
  await page.getByText('Project Alpha').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Access denied');
  await expect(page.getByLabel('Or paste source')).toHaveCount(0);
});

for (const role of ['OWNER', 'ADMIN', 'MEMBER', 'VIEWER'] as const) {
  test(`security actions reflect ${role} permissions`, async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('access_token', 'test-token'));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin === 'http://127.0.0.1:5174') return route.continue();
    if (url.origin !== 'http://127.0.0.1:59999') return route.abort('blockedbyclient');
      const json = (value: unknown) => route.fulfill({ json: value, headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' } });
      if (route.request().method() === 'OPTIONS') return json({});
      if (url.pathname === '/api/me/') return json({ id: 'user', name: 'Test', email: 'test@example.test' });
      if (url.pathname === '/api/workspaces/') return json([{ id: 'workspace', owner: role === 'OWNER' ? 'user' : 'owner', name: 'Workspace' }]);
      if (url.pathname === '/api/workspaces/workspace/members/') return json([{ user: { id: 'user' }, role }]);
      if (url.pathname === '/api/workspaces/workspace/projects/') return json([{ id: 'project', workspace: 'workspace', name: 'Project Alpha', description: '', created_at: '2026-01-01T00:00:00Z' }]);
      if (url.pathname.endsWith('/security-scans/')) return json({ count: 1, page: 1, page_size: 10, results: [{ id: 'scan', language: 'python', created_at: '2026-01-01T00:00:00Z', finding_count: 0, truncated: false }] });
      if (url.pathname.endsWith('/security-scans/scan/')) return json({ id: 'scan', language: 'python', created_at: '2026-01-01T00:00:00Z', finding_count: 0, truncated: false, findings: [] });
      return json([]);
    });
    await page.goto('http://127.0.0.1:5174/projects');
    await page.getByText('Project Alpha').click();
    await page.getByRole('button', { name: 'Security', exact: true }).click();
    await page.getByRole('button', { name: /python.*findings/ }).click();
    await expect(page.getByRole('button', { name: 'Start scan' })).toHaveCount(role === 'VIEWER' ? 0 : 1);
    await expect(page.getByRole('button', { name: 'Delete', exact: true })).toHaveCount(role === 'OWNER' || role === 'ADMIN' ? 1 : 0);
    await expect(page.getByText('No findings were reported.', { exact: false })).toBeVisible();
  });
}

test('a delayed project response cannot appear after switching project or signing out', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('access_token', 'test-token'));
  let release: (() => void) | undefined;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  let requested = false;
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === 'http://127.0.0.1:5174') return route.continue();
    if (url.origin !== 'http://127.0.0.1:59999') return route.abort('blockedbyclient');
    const json = (value: unknown) => route.fulfill({ json: value, headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' } });
    if (route.request().method() === 'OPTIONS') return json({});
    if (url.pathname === '/api/me/') return json({ id: 'user', name: 'Test', email: 'test@example.test' });
    if (url.pathname === '/api/workspaces/') return json([{ id: 'workspace', owner: 'user', name: 'Workspace' }]);
    if (url.pathname === '/api/workspaces/workspace/projects/') return json(['Alpha', 'Beta'].map(name => ({ id: name.toLowerCase(), workspace: 'workspace', name: 'Project ' + name, description: '', created_at: '2026-01-01T00:00:00Z' })));
    if (url.pathname === '/api/projects/alpha/security-scans/') {
      requested = true;
      await delayed;
      return json({ count: 1, page: 1, page_size: 10, results: [{ id: 'secret', language: 'PRIVATE_ALPHA', created_at: '2026-01-01T00:00:00Z', finding_count: 1, truncated: false }] });
    }
    if (url.pathname === '/api/projects/beta/security-scans/') return json({ count: 0, page: 1, page_size: 10, results: [] });
    return json([]);
  });
  await page.goto('http://127.0.0.1:5174/projects');
  await page.getByText('Project Alpha').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  await expect.poll(() => requested).toBe(true);
  await page.getByTitle('Back to Projects').click();
  await page.getByText('Project Beta').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  release?.();
  await expect(page.getByText('No scans on this page.')).toBeVisible();
  await expect(page.getByText('PRIVATE_ALPHA')).toHaveCount(0);
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByText('Security Analyzer')).toHaveCount(0);
});

test('history pagination, severity filtering and truncation are visible', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('access_token', 'test-token'));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === 'http://127.0.0.1:5174') return route.continue();
    if (url.origin !== 'http://127.0.0.1:59999') return route.abort('blockedbyclient');
    const json = (value: unknown) => route.fulfill({ json: value, headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' } });
    if (route.request().method() === 'OPTIONS') return json({});
    if (url.pathname === '/api/me/') return json({ id: 'user', name: 'Test', email: 'test@example.test' });
    if (url.pathname === '/api/workspaces/') return json([{ id: 'workspace', owner: 'user', name: 'Workspace' }]);
    if (url.pathname === '/api/workspaces/workspace/projects/') return json([{ id: 'project', workspace: 'workspace', name: 'Project Alpha', description: '', created_at: '2026-01-01T00:00:00Z' }]);
    const scan = { id: 'scan', language: 'python', created_at: '2026-01-01T00:00:00Z', finding_count: 2, truncated: true };
    if (url.pathname.endsWith('/security-scans/')) return json({ count: 11, page: Number(url.searchParams.get('page')), page_size: 10, results: [scan] });
    if (url.pathname.endsWith('/security-scans/scan/')) return json({ ...scan, findings: ['HIGH', 'LOW'].map(severity => ({ id: severity, rule_id: 'RULE-' + severity, category: severity, severity, confidence: 'MEDIUM', cwe: 'CWE-1', owasp: 'A01', line_number: 1, snippet: '[redacted]', explanation: 'Review.', fix: 'Fix.', task: null })) });
    return json([]);
  });
  await page.goto('http://127.0.0.1:5174/projects');
  await page.getByText('Project Alpha').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(page.getByText('Page 2')).toBeVisible();
  await page.getByRole('button', { name: /python.*findings/ }).click();
  await expect(page.getByText('Report truncated.', { exact: false })).toBeVisible();
  await page.getByLabel('Severity filter').selectOption('LOW');
  await expect(page.getByText('RULE-HIGH')).toHaveCount(0);
  await expect(page.getByText('RULE-LOW')).toBeVisible();
});

test('logout and another user do not receive an earlier delayed report', async ({ page }) => {
  await page.addInitScript(() => { if (!sessionStorage.getItem('seeded')) { localStorage.setItem('access_token', 'test-token'); sessionStorage.setItem('seeded', 'yes'); } });
  let currentUser = 'user1';
  let release: (() => void) | undefined;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  let started = false;
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === 'http://127.0.0.1:5174') return route.continue();
    if (url.origin !== 'http://127.0.0.1:59999') return route.abort('blockedbyclient');
    const json = (value: unknown) => route.fulfill({ json: value, headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' } });
    if (route.request().method() === 'OPTIONS') return json({});
    if (url.pathname === '/api/me/') return json({ id: currentUser, name: 'Test', email: 'test@example.test' });
    if (url.pathname === '/api/workspaces/') return json([{ id: 'workspace', owner: currentUser, name: 'Workspace' }]);
    if (url.pathname === '/api/workspaces/workspace/projects/') return json([{ id: 'project', workspace: 'workspace', name: 'Project Alpha', description: '', created_at: '2026-01-01T00:00:00Z' }]);
    if (url.pathname.endsWith('/security-scans/')) {
      if (currentUser === 'user1') { started = true; await delayed; return json({ count: 1, page: 1, page_size: 10, results: [{ id: 'scan', language: 'PRIVATE_FIRST_USER', created_at: '2026-01-01T00:00:00Z', finding_count: 0, truncated: false }] }); }
      return json({ count: 0, page: 1, page_size: 10, results: [] });
    }
    return json([]);
  });
  await page.goto('http://127.0.0.1:5174/projects');
  await page.getByText('Project Alpha').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  await expect.poll(() => started).toBe(true);
  await page.getByRole('button', { name: 'Sign out' }).click();
  currentUser = 'user2';
  await page.evaluate(() => localStorage.setItem('access_token', 'other-token'));
  await page.goto('http://127.0.0.1:5174/projects');
  await page.getByText('Project Alpha').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  release?.();
  await expect(page.getByText('No scans on this page.')).toBeVisible();
  await expect(page.getByText('PRIVATE_FIRST_USER')).toHaveCount(0);
});

test('a remediation conflict reloads the existing task', async ({ page }) => {
  let linked = false;
  await page.addInitScript(() => localStorage.setItem('access_token', 'test-token'));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === 'http://127.0.0.1:5174') return route.continue();
    if (url.origin !== 'http://127.0.0.1:59999') return route.abort('blockedbyclient');
    const json = (value: unknown, status = 200) => route.fulfill({ status, json: value, headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' } });
    if (route.request().method() === 'OPTIONS') return json({});
    if (url.pathname === '/api/me/') return json({ id: 'user', name: 'Test', email: 'test@example.test' });
    if (url.pathname === '/api/workspaces/') return json([{ id: 'workspace', owner: 'user', name: 'Workspace' }]);
    if (url.pathname === '/api/workspaces/workspace/projects/') return json([{ id: 'project', workspace: 'workspace', name: 'Project Alpha', description: '', created_at: '2026-01-01T00:00:00Z' }]);
    const scan = { id: 'scan', language: 'python', created_at: '2026-01-01T00:00:00Z', finding_count: 1, truncated: false };
    if (url.pathname.endsWith('/security-scans/')) return json({ count: 1, page: 1, page_size: 10, results: [scan] });
    if (url.pathname.endsWith('/task/')) { linked = true; return json({ detail: 'Already linked' }, 409); }
    if (url.pathname.endsWith('/security-scans/scan/')) return json({ ...scan, findings: [{ id: 'finding', rule_id: 'PY-EXEC', category: 'Execution', severity: 'HIGH', confidence: 'MEDIUM', cwe: 'CWE-1', owasp: 'A01', line_number: 1, snippet: '[redacted]', explanation: 'Review.', fix: 'Fix.', task: linked ? { id: 'task', number: 3, status: 'TODO' } : null }] });
    return json([]);
  });
  await page.goto('http://127.0.0.1:5174/projects');
  await page.getByText('Project Alpha').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  await page.getByRole('button', { name: /python.*findings/ }).click();
  await page.getByRole('button', { name: 'Create remediation task' }).click();
  await expect(page.getByRole('button', { name: /Task #3/ })).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('Conflict');
});

test('a delayed history response cannot restore data after authorization failure', async ({ page }) => {
  let release: (() => void) | undefined;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  let completed: (() => void) | undefined;
  const finished = new Promise<void>(resolve => { completed = resolve; });
  let started = false;
  await page.addInitScript(() => localStorage.setItem('access_token', 'test-token'));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === 'http://127.0.0.1:5174') return route.continue();
    if (url.origin !== 'http://127.0.0.1:59999') return route.abort('blockedbyclient');
    const json = (value: unknown, status = 200) => route.fulfill({ status, json: value, headers: { 'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': '*' } });
    if (route.request().method() === 'OPTIONS') return json({});
    if (url.pathname === '/api/me/') return json({ id: 'user', name: 'Test', email: 'test@example.test' });
    if (url.pathname === '/api/workspaces/') return json([{ id: 'workspace', owner: 'user', name: 'Workspace' }]);
    if (url.pathname === '/api/workspaces/workspace/projects/') return json([{ id: 'project', workspace: 'workspace', name: 'Project Alpha', description: '', created_at: '2026-01-01T00:00:00Z' }]);
    if (url.pathname.endsWith('/security-scans/')) {
      if (route.request().method() === 'POST') return json({ detail: 'Forbidden' }, 403);
      if (url.searchParams.get('page') === '2') { started = true; await delayed; try { return await json({ count: 11, page: 2, page_size: 10, results: [{ id: 'old', language: 'PRIVATE_HISTORY', created_at: '2026-01-01T00:00:00Z', finding_count: 0, truncated: false }] }); } finally { completed?.(); } }
      return json({ count: 11, page: 1, page_size: 10, results: [] });
    }
    return json([]);
  });
  await page.goto('http://127.0.0.1:5174/projects');
  await page.getByText('Project Alpha').click();
  await page.getByRole('button', { name: 'Security', exact: true }).click();
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await expect.poll(() => started).toBe(true);
  await page.getByLabel('Or paste source').fill('private source');
  await page.getByRole('button', { name: 'Start scan' }).click();
  await expect(page.getByRole('alert')).toContainText('Access denied');
  release?.();
  await finished;
  await expect(page.getByText('PRIVATE_HISTORY')).toHaveCount(0);
  await expect(page.getByLabel('Or paste source')).toHaveCount(0);
});

import { test as base } from '@playwright/test';

export function verifiedOrigins(env: NodeJS.ProcessEnv) {
  const front = env.ISOLATED_FRONTEND_ORIGIN;
  const api = env.ISOLATED_API_ORIGIN;
  if (!front || !api) throw new Error('Browser isolation configuration is missing.');
  const ui = new URL(front);
  const backend = new URL(api);
  if (ui.origin !== front || backend.origin !== api ||
      ui.hostname !== '127.0.0.1' || backend.hostname !== 'localhost' ||
      ui.protocol !== 'http:' || backend.protocol !== 'http:' ||
      ui.port !== '5175' || !backend.port || ['8000', '5432', '5173'].includes(backend.port) ||
      ui.port === backend.port || !env.ISOLATED_RUN_ID || !/^[0-9a-f]{32}$/.test(env.ISOLATED_RUN_ID)) {
    throw new Error('Browser isolation configuration is unsafe.');
  }
  return { front, api };
}

export const test = base.extend({
  page: async ({ page }, runPage) => {
    const { front, api } = verifiedOrigins(process.env);
    const response = await fetch(front + '/src/api/axios.ts', { redirect: 'error' });
    const source = await response.text();
    if (!response.ok || !source.includes(process.env.ISOLATED_RUN_ID!) || !source.includes(api)) {
      throw new Error('Isolated frontend identity or API configuration mismatch.');
    }
    await page.route('**/*', async route => {
      const origin = new URL(route.request().url()).origin;
      if (origin !== front && origin !== api) return route.abort('blockedbyclient');
      return route.continue();
    });
    await page.routeWebSocket('**/*', socket => socket.close());
    await runPage(page);
  },
});

import { chromium } from 'playwright';
const BASE = 'http://pos.localhost:8080', OUT = process.argv[2];
const b = await chromium.launch();
const p = await (await b.newContext({ viewport: { width: 1500, height: 900 }, deviceScaleFactor: 2 })).newPage();
const errs = []; p.on('pageerror', e => errs.push(String(e).slice(0, 160)));
await p.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' });
await p.fill('#login_email', 'cashier@etham.co.ke'); await p.fill('#login_password', 'Cashier@2026'); await p.click('button.btn-login');
await p.waitForURL(/\/app|\/desk/, { timeout: 60000 }).catch(() => {});
await p.goto(`${BASE}/app/restaurant-manage`, { waitUntil: 'domcontentloaded' }); await p.waitForTimeout(14000); await p.screenshot({ path: `${OUT}_till.png` });

await p.screenshot({ path: `${OUT}_left.png`, clip: { x: 0, y: 900 - 140, width: 750, height: 140 } });
await p.screenshot({ path: `${OUT}_right.png`, clip: { x: 750, y: 900 - 140, width: 750, height: 140 } });
await p.waitForTimeout(600);
await p.screenshot({ path: `${OUT}_left2.png`, clip: { x: 0, y: 900 - 140, width: 750, height: 140 } });
await p.setViewportSize({ width: 600, height: 900 }); await p.waitForTimeout(1500);

await p.screenshot({ path: `${OUT}_narrow.png`, clip: { x: 0, y: 900 - 80, width: 600, height: 80 } });
console.log('errors', JSON.stringify(errs));
await b.close();

// The bill panel on the pad: the dish editor row is drawn on a table whose name has a space,
// the list runs down to it, a picked dish is tinted with no empty strip under it, and the bin
// is off once a dish has gone to the kitchen.
import { chromium } from 'playwright';
const BASE = process.env.BASE || 'http://pos.localhost:8080', TABLE = process.env.TABLE || 'Table 9';
const GUEST = 'Cart ' + Date.now().toString().slice(-4);
const b = await chromium.launch();
const p = await (await b.newContext({ viewport: { width: 1500, height: 900 } })).newPage();
const report = []; const ok = (n, pass, d = '') => { report.push(pass); console.log(`${pass ? 'PASS' : 'FAIL'}  ${n}${d ? '  — ' + String(d).slice(0, 220) : ''}`); };
const errs = []; p.on('pageerror', e => errs.push(String(e).slice(0, 120)));

await p.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' });
await p.fill('#login_email', 'cashier@etham.co.ke'); await p.fill('#login_password', 'Cashier@2026'); await p.click('button.btn-login');
await p.waitForURL(/\/app|\/desk/, { timeout: 60000 }).catch(() => {});
await p.goto(`${BASE}/app/restaurant-manage`, { waitUntil: 'domcontentloaded' }); await p.waitForTimeout(15000);
await p.getByText('R 2', { exact: true }).first().click().catch(() => {}); await p.waitForTimeout(3000);
await p.evaluate(() => localStorage.removeItem('rm_waiter_session'));
await p.getByRole('button', { name: 'Seat guest' }).click(); await p.waitForTimeout(2500);
let d = p.locator('.modal.show').last();
await d.locator('select').first().selectOption('Amina Test'); await d.locator('input[type="password"]').fill('1111'); await d.getByRole('button', { name: 'Sign in' }).click(); await p.waitForTimeout(3000);
d = p.locator('.modal.show').last();
await d.locator('input[data-fieldname="guest_name"]').fill(GUEST); await d.locator('input[data-fieldname="covers"]').fill('1'); await d.locator('input[data-fieldname="covers"]').press('Tab'); await p.waitForTimeout(3000);
const opts = await d.locator('select[data-fieldname="table"] option').allTextContents();
await d.locator('select[data-fieldname="table"]').selectOption({ label: opts.find(o => o.includes(TABLE)) });
await d.getByRole('button', { name: 'Seat & open order' }).click(); await p.waitForTimeout(9000);
const cards = p.locator('.order-manage .small-box.item:visible'); await cards.first().waitFor({ timeout: 45000 });
for (let i = 0; i < 9; i++) { await cards.nth(i).locator('.add-item').click({ force: true }); await p.waitForTimeout(1800); }

const panel = () => p.evaluate(() => {
  const q = s => document.querySelector('.order-manage ' + s), box = e => e.getBoundingClientRect();
  const list = q('.panel-order-items'); list.scrollTop = list.scrollHeight;
  const editor = q('.panel-order-edit'), pad = q('.pad-container'), tab = q('.tab.items-cart'), picked = q('.products-list li.selected');
  const lines = [...list.querySelectorAll('.products-list li')].filter(l => box(l).height > 0);
  return {
    id: editor.id, cells: editor.querySelectorAll('td').length,
    labels: [...editor.querySelectorAll('th')].map(t => t.innerText.trim()).filter(Boolean).join('/'),
    qty: ((editor.querySelector('[name="qty"]') || {}).innerText || '').trim(),
    listToEditor: Math.round(box(editor).top - box(list).bottom), lastLineToEditor: Math.round(box(editor).top - box(lines[lines.length - 1]).bottom),
    editorToPad: Math.round(box(pad).top - box(editor).bottom), padToBottom: Math.round(box(tab).bottom - box(pad).bottom),
    badge: (() => { const el = q('.pad-container .badge-btn'); if (!el) return null; const b = box(el), o = box(q('.pad-container .btn-order')); return b.width > 0 && b.top >= o.top - 3 && b.bottom <= o.bottom + 3 && b.left >= o.left - 3 && b.right <= o.right + 3; })(),
    strip: picked ? Math.round(box(picked.querySelector('.card-footer')).height) : -1,
    tint: picked ? getComputedStyle(picked).backgroundColor : 'none picked',
  };
});

let m = await panel();
ok('the dish editor row is drawn on a table whose name has a space', / /.test(m.id) && m.cells === 6 && m.labels === 'Qty/Discount/Rate', JSON.stringify(m));
ok('it carries the picked dish\'s quantity', m.qty === '1', m.qty);
ok('the bill list runs down to the editor row', m.listToEditor === 0 && m.lastLineToEditor >= 0 && m.lastLineToEditor <= 8, `${m.listToEditor}px, last line ${m.lastLineToEditor}px`);
ok('the editor row sits on the number pad, and the pad on the bottom', m.editorToPad === 0 && m.padToBottom === 0, `${m.editorToPad}px, ${m.padToBottom}px`);
ok('the unsent count sits on the Order button, not over the bill', m.badge === true);
ok('a picked dish has no empty strip under it', m.strip === 0, `${m.strip}px`);
ok('and is tinted teal', m.tint === 'rgb(230, 245, 242)', m.tint);

const bill = () => p.locator('.order-manage .products-list li:visible').count();
const before = await bill();
await p.locator('.order-manage .pad-btn.btn-order').first().dblclick({ force: true }); await p.waitForTimeout(7000);
await p.locator('.order-manage .products-list li:visible').last().locator('.widget-user-header').click({ force: true }); await p.waitForTimeout(1500);
const bin = p.locator('.order-manage .panel-order-edit [name="trash"]');
ok('the bin is off for a dish that has gone to the kitchen', await bin.isDisabled());
await bin.dblclick({ force: true }); await p.waitForTimeout(3000);
ok('and a double-tap on it takes nothing off the bill', (await bill()) === before, `${before} -> ${await bill()}`);
await p.locator('.order-manage .products-list li.selected .widget-user-header').click({ force: true }).catch(() => {}); await p.waitForTimeout(1200);

await p.setViewportSize({ width: 500, height: 927 }); await p.waitForTimeout(2500);
await p.locator('.order-manage .items-cart-action:visible').first().click({ force: true }).catch(() => {}); await p.waitForTimeout(1500);
m = await panel();
ok('on a narrow screen the list still runs down to the editor row', m.cells === 6 && m.listToEditor === 0 && m.lastLineToEditor >= 0 && m.lastLineToEditor <= 8 && m.editorToPad === 0, JSON.stringify(m));

await p.evaluate(async (t) => { const r = await frappe.db.get_list('Restaurant Object', { filters: { description: t }, fields: ['name'] }); if (r[0]) await frappe.call('restaurant_management.house.release_table', { table: r[0].name }); }, TABLE).catch(() => null);
ok('no page errors', errs.length === 0, errs.join(' | '));
console.log(`\nRESULT ${report.filter(Boolean).length}/${report.length}`);
await b.close();
process.exit(report.every(Boolean) ? 0 : 1);

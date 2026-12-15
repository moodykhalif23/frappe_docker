// The payment notice: a banner along the bottom, sitting on the till's footer, with a ticking countdown when
// that is switched on; the floor starts under the page head and, like the order pad, ends above the banner.
// Skips (exit 2) while the rm_payment_due default is empty.
import { chromium } from 'playwright';
const BASE = process.env.BASE || 'http://pos.localhost:8080', TABLE = process.env.TABLE || 'Table 9';
const b = await chromium.launch();
const p = await (await b.newContext({ viewport: { width: 1500, height: 900 } })).newPage();
const report = []; const ok = (n, pass, d = '') => { report.push(pass); console.log(`${pass ? 'PASS' : 'FAIL'}  ${n}${d ? '  — ' + String(d).slice(0, 220) : ''}`); };
const errs = []; p.on('pageerror', e => errs.push(String(e).slice(0, 120)));

await p.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' });
await p.fill('#login_email', 'cashier@etham.co.ke'); await p.fill('#login_password', 'Cashier@2026'); await p.click('button.btn-login');
await p.waitForURL(/\/app|\/desk/, { timeout: 60000 }).catch(() => {});
await p.goto(`${BASE}/app/restaurant-manage`, { waitUntil: 'domcontentloaded' }); await p.waitForTimeout(15000);
const on = await p.evaluate(() => frappe.boot.sysdefaults.rm_payment_due || '');
if (!on) { console.log('REFUSING: the notice is off (no rm_payment_due default)'); await b.close(); process.exit(2); }

const box = (s) => p.evaluate((s) => { const e = [...document.querySelectorAll(s)].find(x => x.getBoundingClientRect().height > 0); if (!e) return null; const r = e.getBoundingClientRect(); return { top: Math.round(r.top), bottom: Math.round(r.bottom) }; }, s);
const bar = await box('.rm-notice'), foot = await box('.sidebar-footer'), floor = await box('.restaurant-manage');
ok('the bar sits on the till footer, and the footer on the bottom', bar && bar.bottom === foot.top && foot.bottom === 900, `bar ${bar && bar.top}-${bar && bar.bottom}, footer ${foot.top}-${foot.bottom}`);
if (await p.locator('.rm-notice-clock').count()) {
	const clockText = async () => (await p.locator('.rm-notice-clock').innerText()).replace(/\s+/g, ' ').trim();
	const t1 = await clockText(); await p.waitForTimeout(2200);
	const t2 = await clockText();
	ok('the countdown ticks', /Due in \d+d \d\dh \d\dm \d\ds|Payment overdue/.test(t2) && (t1 !== t2 || /overdue/.test(t2)), `${t1} -> ${t2}`);
} else console.log('NOTE  the countdown is commented out in payment_notice.js');
const head = await box('.page-head');
ok('the floor starts right under the page head', floor.top === head.bottom, `head ends ${head.bottom}, floor starts ${floor.top}`);
ok('the floor ends where the bar starts', floor.bottom <= bar.top, `floor ${floor.bottom}, bar ${bar.top}`);

await p.getByText('R 2', { exact: true }).first().click().catch(() => {}); await p.waitForTimeout(3000);
await p.evaluate(() => localStorage.removeItem('rm_waiter_session'));
await p.getByRole('button', { name: 'Seat guest' }).click(); await p.waitForTimeout(2500);
let d = p.locator('.modal.show').last();
await d.locator('select').first().selectOption('Amina Test'); await d.locator('input[type="password"]').fill('1111'); await d.getByRole('button', { name: 'Sign in' }).click(); await p.waitForTimeout(3000);
d = p.locator('.modal.show').last();
await d.locator('input[data-fieldname="guest_name"]').fill('Notice ' + Date.now().toString().slice(-4)); await d.locator('input[data-fieldname="covers"]').fill('1'); await d.locator('input[data-fieldname="covers"]').press('Tab'); await p.waitForTimeout(3000);
const opts = await d.locator('select[data-fieldname="table"] option').allTextContents();
await d.locator('select[data-fieldname="table"]').selectOption({ label: opts.find(o => o.includes(TABLE)) });
await d.getByRole('button', { name: 'Seat & open order' }).click(); await p.waitForTimeout(9000);
await p.locator('.order-manage .small-box.item:visible').first().waitFor({ timeout: 45000 });
const pad = await box('.order-manage .pad-container'), bar2 = await box('.rm-notice'), foot2 = await box('.sidebar-footer');
ok('on the order pad the keys end above the bar, and the bar on the footer', pad.bottom <= bar2.top && bar2.bottom === foot2.top, `pad ${pad.bottom}, bar ${bar2.top}-${bar2.bottom}, footer ${foot2.top}`);

await p.evaluate(async (t) => { const r = await frappe.db.get_list('Restaurant Object', { filters: { description: t }, fields: ['name'] }); if (r[0]) await frappe.call('restaurant_management.house.release_table', { table: r[0].name }); }, TABLE).catch(() => null);
ok('no page errors', errs.length === 0, errs.join(' | '));
console.log(`\nRESULT ${report.filter(Boolean).length}/${report.length}`);
await b.close();
process.exit(report.every(Boolean) ? 0 : 1);

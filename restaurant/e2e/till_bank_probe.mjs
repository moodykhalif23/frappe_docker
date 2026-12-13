// A bank sweep from the M-Pesa till can be recorded as one, on the phone page and at the till.
import { chromium } from 'playwright';
const BASE = process.env.BASE || 'http://pos.localhost:8080';
const b = await chromium.launch(); const p = await (await b.newContext({ viewport: { width: 1400, height: 900 } })).newPage();
const report = []; const ok = (n, pass, d = '') => { report.push(pass); console.log(`${pass ? 'PASS' : 'FAIL'}  ${n}${d ? '  — ' + String(d).slice(0, 220) : ''}`); };
const code = 'TWP' + Math.random().toString(36).slice(2, 9).toUpperCase().padEnd(7, 'X');

await p.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' });
await p.fill('#login_email', 'cashier@etham.co.ke'); await p.fill('#login_password', 'Cashier@2026'); await p.click('button.btn-login');
await p.waitForURL(/\/app|\/desk/, { timeout: 60000 }).catch(() => {});

await p.goto(`${BASE}/till-withdrawal`, { waitUntil: 'domcontentloaded' });
const phone = await p.locator('#tw-purpose option').allInnerTexts();
ok('the phone page offers Bank settlement', phone.includes('Bank settlement'), phone.join(', '));

await p.goto(`${BASE}/app/restaurant-manage`, { waitUntil: 'domcontentloaded' }); await p.waitForTimeout(12000);
await p.evaluate(() => { window.RM_close_day.withdrawal(); });
await p.waitForTimeout(1500);
const d = p.locator('.modal.show').last();
const purpose = d.locator('select[data-fieldname="purpose"]');
const till = await purpose.locator('option').allInnerTexts().catch(() => []);
ok('the till dialog asks what the money was for', till.includes('Owner withdrawal') && till.includes('Bank settlement'), till.join(', '));

await purpose.selectOption('Bank settlement');
await d.locator('input[data-fieldname="amount"]').fill('750');
await d.locator('input[data-fieldname="reference"]').fill(code);
await d.locator('input[data-fieldname="reference"]').press('Tab');
await d.locator('.modal-footer .btn-primary').first().click();
await p.waitForTimeout(5000);

const saved = await p.evaluate(async (c) => (await frappe.call('frappe.client.get_list', {
  doctype: 'Till Withdrawal', filters: { reference: c }, fields: ['name', 'purpose', 'account', 'amount', 'docstatus', 'journal_entry'],
})).message[0], code);
ok('recorded from the till as a Bank settlement', saved && saved.purpose === 'Bank settlement' && saved.docstatus === 1, JSON.stringify(saved));
ok('posted to the bank ledger, not Owner\'s Drawings', saved && /^Bank - /.test(saved.account) && saved.journal_entry, saved && saved.account);

console.log(`RESULT ${report.filter(Boolean).length}/${report.length}`);
await b.close();
process.exit(report.every(Boolean) ? 0 : 1);

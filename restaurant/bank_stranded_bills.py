# Banks paid POS bills that no closing took, one Sales Invoice per day dated that day. run() only lists.
import frappe
from erpnext.accounts.doctype.pos_invoice_merge_log.pos_invoice_merge_log import consolidate_pos_invoices


def stranded(before):
	return frappe.get_all(
		"POS Invoice",
		filters={"docstatus": 1, "consolidated_invoice": ["in", ["", None]], "posting_date": ["<", before]},
		fields=["name as pos_invoice", "posting_date", "grand_total", "customer", "is_return", "return_against"],
		order_by="posting_date, posting_time",
	)


def run(apply=0, before=None):
	by_day = {}
	for bill in stranded(before or frappe.utils.today()):
		by_day.setdefault(str(bill.posting_date), []).append(bill)
	for day, bills in sorted(by_day.items()):
		print("%s  %3d bills  %12s" % (day, len(bills), frappe.utils.fmt_money(sum(b.grand_total for b in bills))))
		if int(apply):
			consolidate_pos_invoices(pos_invoices=bills)
			frappe.db.commit()
			print("    banked as", sorted({frappe.db.get_value("POS Invoice", b.pos_invoice, "consolidated_invoice") for b in bills}))

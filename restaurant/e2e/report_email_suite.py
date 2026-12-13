import email
import re

import frappe
from frappe.utils import today

HEADERS = ["Date", "Item Name", "Stock UOM", "In Qty", "Out Qty", "Balance Qty", "Warehouse", "Avg Rate",
		   "Balance Value", "Value Change", "Voucher Type", "Voucher #"]
ITEM = "RE Suite Tilapia"
TO = "stock-suite@example.com"
results = []


def ok(name, cond, detail=""):
	results.append(bool(cond))
	print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("   [%s]" % detail) if detail else ""))


def stock_entry(purpose, company, warehouse, qty, rate=None):
	row = {"item_code": ITEM, "qty": qty, ("t_warehouse" if rate else "s_warehouse"): warehouse}
	if rate:
		row["basic_rate"] = rate
	entry = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": purpose, "purpose": purpose,
							"company": company, "items": [row]})
	entry.insert()
	entry.submit()
	return entry.name


def report(company, **more):
	fields = {"doctype": "Auto Email Report", "report": "Stock Ledger", "report_type": "Script Report",
			  "user": "Administrator", "format": "HTML", "frequency": "Daily", "email_to": TO, "enabled": 1,
			  "dynamic_date_period": "Daily", "from_date_field": "from_date", "to_date_field": "to_date",
			  "description": "every <stock> movement",
			  "filters": frappe.as_json({"company": company, "item_code": [ITEM], "valuation_field_type": "Currency"})}
	fields.update(more)
	return frappe.get_doc(fields)


def cells(html, tag):
	return [re.sub(r"<[^>]+>", "", c) for c in re.findall(r"<%s [^>]*>(.*?)</%s>" % (tag, tag), html, re.S)]


def run():
	frappe.set_user("Administrator")
	company = frappe.defaults.get_defaults().get("company")
	warehouse = frappe.db.get_value("Warehouse", {"company": company, "warehouse_name": "Stores"}, "name")
	try:
		frappe.get_doc({"doctype": "Item", "item_code": ITEM, "item_name": ITEM, "item_group": "All Item Groups",
						"stock_uom": "Kg", "is_stock_item": 1}).insert()
		received = stock_entry("Material Receipt", company, warehouse, 20, 350.5)
		issued = stock_entry("Material Issue", company, warehouse, 0.5)

		html = report(company).get_report_content()
		ok("the stock ledger email has its twelve columns, in order", cells(html, "th") == HEADERS, cells(html, "th"))
		body = cells(html, "td")
		rows = [body[i:i + len(HEADERS)] for i in range(0, len(body), len(HEADERS))]
		ok("one line per movement", len(rows) == 2, len(rows))
		ok("a delivery shows what came in, the balance and its value",
		   rows[0][1:10] == [ITEM, "Kg", "20", "0", "20", warehouse, "350.50", "7,010.00", "7,010.00"], rows[0])
		ok("an issue shows what went out, part units included",
		   rows[1][3:10] == ["0", "-0.5", "19.5", warehouse, "350.50", "6,834.75", "-175.25"], rows[1])
		ok("each line names its voucher", [r[11] for r in rows] == [received, issued], [r[11] for r in rows])
		ok("nothing in it is a link", "<a " not in html)
		ok("it says whose stock and which dates", company in html and " to %s" % frappe.utils.format_date(today(), "d MMM yyyy") in html)
		ok("the description is escaped", "every &lt;stock&gt; movement" in html)

		quiet = {"dynamic_date_period": "", "filters": frappe.as_json(
			{"company": company, "item_code": [ITEM], "from_date": "1990-01-01", "to_date": "1990-01-02"})}
		ok("a day with no movements says so", "Nothing was recorded for these dates." in report(company, **quiet).get_report_content())
		ok("and is not sent when only days with data are wanted",
		   report(company, send_if_data=1, **quiet).get_report_content() is None)
		ok("a spreadsheet copy is still frappe's own", report(company, format="XLSX").get_report_content()[:2] == b"PK")

		if not frappe.db.exists("Email Account", {"default_outgoing": 1, "enable_outgoing": 1}):
			frappe.get_doc({"doctype": "Email Account", "name": "Report email suite", "email_account_name": "Report email suite",
							"email_id": TO, "enable_outgoing": 1, "default_outgoing": 1, "smtp_server": "localhost",
							"smtp_port": 25, "no_smtp_authentication": 1}).db_insert()
			frappe.local.outgoing_email_account = {}
		saved = report(company).insert()
		jobs, enqueue = [], frappe.enqueue
		frappe.enqueue = lambda method, **job: jobs.append(job)
		try:
			frappe.get_doc("Auto Email Report", saved.name).send()
		finally:
			frappe.enqueue = enqueue
		to = [r for job in jobs for r in job["final_recipients"]]
		sent = "".join(part.get_payload(decode=True).decode() for job in jobs
					   for part in email.message_from_string(job["queue_data"]["message"]).walk()
					   if part.get_content_type() == "text/html")
		ok("the saved report sends this layout to its recipients",
		   to == [TO] and "border-collapse:collapse" in sent and "350.50" in sent, "%s / %d chars" % (to, len(sent)))
	finally:
		frappe.db.rollback()
		frappe.local.outgoing_email_account = {}
	print("%d/%d passed" % (sum(results), len(results)))
	assert all(results)

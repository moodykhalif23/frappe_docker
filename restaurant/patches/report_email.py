import frappe
from frappe import _
from frappe.email.doctype.auto_email_report.auto_email_report import AutoEmailReport as FrappeAutoEmailReport
from frappe.utils import cstr, escape_html, flt, format_date, format_datetime

NUMERIC = ("Currency", "Float", "Int", "Percent")
COLUMNS = {
	"Stock Ledger": [
		"date", "item_name", "stock_uom", "in_qty", "out_qty", "qty_after_transaction", "warehouse",
		"valuation_rate", "stock_value", "stock_value_difference", "voucher_type", "voucher_no",
	],
}
SHORT_LABELS = {"valuation_rate": "Avg Rate"}
CELL = "padding:6px 8px;border-bottom:1px solid #d1d8dd;font-size:13px;color:#1f2328;vertical-align:top"


class AutoEmailReport(FrappeAutoEmailReport):
	def get_report_content(self):
		if self.format != "HTML" or self.report not in COLUMNS:
			return super().get_report_content()
		self.filters = frappe.parse_json(self.filters) if self.filters else {}
		if self.dynamic_date_filters_set():
			self.prepare_dynamic_filters()
		columns, data = frappe.get_doc("Report", self.report).get_data(
			user=self.user, filters=self.filters, as_dict=True, ignore_prepared_report=True, are_default_filters=False
		)
		if not data and self.send_if_data:
			return None
		return _page(self, columns, data)


def _page(report, columns, data):
	by_name = {c.get("fieldname"): c for c in columns}
	columns = [by_name[f] for f in COLUMNS[report.report] if f in by_name]
	filters = report.filters or {}
	dates = [filters.get(f) for f in (report.from_date_field, report.to_date_field) if f and filters.get(f)]
	about = " · ".join(
		escape_html(cstr(part))
		for part in (filters.get("company"), report.description, " to ".join(format_date(d, "d MMM yyyy") for d in dates))
		if part
	)
	if data:
		head = "".join(
			f'<th style="{CELL};font-weight:bold;border-bottom:2px solid #8d99a6;text-align:{_side(c)}">'
			f'{escape_html(_(SHORT_LABELS.get(c.get("fieldname")) or c.get("label")))}</th>'
			for c in columns
		)
		rows = "".join(
			"<tr>"
			+ "".join(
				f'<td style="{CELL};text-align:{_side(c)};white-space:{"nowrap" if _fixed(c) else "normal"}">'
				f'{_cell(row.get(c.get("fieldname")), c.get("fieldtype"))}</td>'
				for c in columns
			)
			+ "</tr>"
			for row in data
		)
		body = f'<table style="border-collapse:collapse;width:100%"><tr>{head}</tr>{rows}</table>'
	else:
		body = f'<p style="margin:0;font-size:14px">{escape_html(_("Nothing was recorded for these dates."))}</p>'
	return (
		'<div style="font-family:Arial,Helvetica,sans-serif;color:#1f2328">'
		f'<p style="margin:0;font-size:16px;font-weight:bold">{escape_html(report.name)}</p>'
		f'<p style="margin:0 0 10px;font-size:13px;color:#5b6168">{about}</p>{body}</div>'
	)


def _side(column):
	return "right" if column.get("fieldtype") in NUMERIC else "left"


def _fixed(column):
	return column.get("fieldtype") in (*NUMERIC, "Date", "Datetime")


def _cell(value, fieldtype):
	if value in (None, ""):
		return ""
	if fieldtype == "Currency":
		return f"{flt(value):,.2f}"
	if fieldtype in NUMERIC:
		return f"{flt(value, 3):,.3f}".rstrip("0").rstrip(".")
	if fieldtype == "Datetime":
		return format_datetime(value, "d MMM HH:mm")
	if fieldtype == "Date":
		return format_date(value, "d MMM yyyy")
	return escape_html(cstr(value))

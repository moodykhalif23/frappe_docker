# rm_whole_shift: erpnext's closing banked only the opener's bills; the pad bills under any login.
import sys

sys.path.insert(0, "/tmp")
from _patchlib import once  # noqa: E402

CLOSING = "apps/erpnext/erpnext/accounts/doctype/pos_closing_entry/pos_closing_entry.py"

QUERY = "\t\t.where(\n\t\t\t(InvoiceDocType.owner == user)\n\t\t\t& (InvoiceDocType.docstatus == 1)\n"
OWNER_CHECKS = (
	"\t\t\tif pos_invoice.owner != self.user:\n"
	"\t\t\t\tinvalid_row.setdefault(\"msg\", []).append(\n"
	"\t\t\t\t\t_(\"POS Invoice isn't created by user {}\").format(frappe.bold(self.owner))\n"
	"\t\t\t\t)\n",
	"\t\t\tif sales_invoice.owner != self.user:\n"
	"\t\t\t\tinvalid_row.setdefault(\"msg\", []).append(\n"
	"\t\t\t\t\t_(\"Sales Invoice isn't created by user {}\").format(frappe.bold(self.owner))\n"
	"\t\t\t\t)\n",
)


def whole_shift(s):
	for anchor in (QUERY,) + OWNER_CHECKS:
		if s.count(anchor) != 1:
			raise SystemExit("whole shift: anchor is not unique in %s:\n%s" % (CLOSING, anchor))
	s = s.replace(QUERY, "\t\t.where(\n"
	              "\t\t\t# rm_whole_shift: the pad bills into the profile's one shift under any login\n"
	              "\t\t\t(InvoiceDocType.docstatus == 1)\n", 1)
	for anchor in OWNER_CHECKS:
		s = s.replace(anchor, "", 1)
	return s


once(CLOSING, "rm_whole_shift", whole_shift, "whole shift: closing banks every login's bills")

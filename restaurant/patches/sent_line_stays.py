import sys

sys.path.insert(0, "/tmp")
from _patchlib import once  # noqa: E402

APP = "apps/restaurant_management/restaurant_management"
ITEM_JS = APP + "/public/restaurant/js/order-item-class.js"
ORDER_PY = APP + "/restaurant_management/doctype/table_order/table_order.py"
MARK = "rm_sent_line_stays"

WAS_VOIDABLE = (
    '    // rm_kot_rounds_js: a line the kitchen has picked up could always be\n'
    '    // voided while it sat at "Sent"; rounds must not quietly take that away\n'
    '    this.status_enabled_for_delete = [this.attending_status, "Pending", "Sent",\n'
    '                                      "Processing", "Completed", "Delivered",\n'
    '                                      null, undefined, ""];'
)
STAYS = (
    '    // %s: a dish that has gone to the kitchen stays on the bill\n'
    '    this.status_enabled_for_delete = this.status_enabled_for_edit;' % MARK
)

DELETES = "        frappe.db.delete('Order Entry Item', {'identifier': item})\n"
REFUSES = (
    '        # %s: the pad hides the bin on a fired dish; this is the same rule for a direct call\n'
    '        if not unrestricted and status not in (status_attending, "Pending", "", None):\n'
    '            frappe.throw(_("{0} has gone to the kitchen, so it stays on the bill. "\n'
    '                           "The cashier can void the check with Release.").format(\n'
    '                frappe.db.get_value("Order Entry Item", {"identifier": item}, "item_name")))\n' % MARK
)


def swap(old, new):
    def apply(text):
        assert text.count(old) == 1, "sent_line_stays: anchor found %d times" % text.count(old)
        return text.replace(old, new, 1)
    return apply


once(ITEM_JS, MARK, swap(WAS_VOIDABLE, STAYS), "sent_line_stays js")
once(ORDER_PY, MARK, swap(DELETES, REFUSES + DELETES), "sent_line_stays server")

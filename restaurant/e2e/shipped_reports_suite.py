import frappe
from restaurant_management import house

MONTH = "Etham Month Report"
results = []


def ok(name, cond, detail=""):
    results.append(bool(cond))
    print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("   [%s]" % detail) if detail else ""))


def run():
    frappe.set_user("Administrator")
    repo = {n: house._shipped_asset(f) for n, _, f in house.SHIPPED_PRINT_FORMATS}

    house.ensure_custom_fields()
    frappe.db.commit()
    ok("the sales report doctype exists", frappe.db.exists("DocType", "Etham Sales Report"))
    ok("as a custom doctype", frappe.db.get_value("DocType", "Etham Sales Report", "custom") == 1)
    ok("printing it defaults to the report",
       frappe.db.get_value("DocType", "Etham Sales Report", "default_print_format") == "Etham Sales Report")
    for n, html in repo.items():
        ok("%s is the repo's copy" % n, frappe.db.get_value("Print Format", n, "html") == html)
    ok("a second run changes nothing", house.ensure_shipped_print_formats() == [])

    edited = repo[MONTH] + "\n<!-- edited on live -->"
    frappe.db.set_value("Print Format", MONTH, "html", edited)
    ok("a live edit is reported as drift", house.ensure_shipped_print_formats() == [MONTH])
    ok("and left as it is", frappe.db.get_value("Print Format", MONTH, "html") == edited)

    older = "<p>an older shipped version</p>"
    frappe.db.set_value("Print Format", MONTH, "html", older)
    frappe.db.set_default("rm_shipped_print_format::" + MONTH, house._content_hash(older))
    ok("a copy untouched since an older ship is updated",
       house.ensure_shipped_print_formats() == [] and frappe.db.get_value("Print Format", MONTH, "html") == repo[MONTH])
    frappe.db.commit()

    closing = frappe.db.get_value("POS Closing Entry", {"docstatus": 1}, "name", order_by="creation desc")
    if not closing:
        print("CLOSE", house.close_day(force=1))
        frappe.db.commit()
        closing = frappe.db.get_value("POS Closing Entry", {"docstatus": ["<", 2]}, "name", order_by="creation desc")
    ok("there is a closed day to print", closing, closing)

    month = frappe.get_print("POS Closing Entry", closing, print_format=MONTH)
    ok("the month report renders on it", "Monthly Report" in month and "Item sales" in month, "%d chars" % len(month))

    today = frappe.utils.today()
    sr = frappe.get_doc({"doctype": "Etham Sales Report", "from_date": frappe.utils.get_first_day(today),
                         "to_date": today}).insert(ignore_permissions=True)
    sales = frappe.get_print("Etham Sales Report", sr.name, print_format="Etham Sales Report")
    ok("the sales report renders over this month", "Sales Report" in sales and "Payments" in sales, "%d chars" % len(sales))
    group = frappe.db.get_value("Item", {"item_group": ["is", "set"], "is_sales_item": 1}, "item_group")
    sr.item_group = group
    sr.save(ignore_permissions=True)
    by_group = frappe.get_print("Etham Sales Report", sr.name, print_format="Etham Sales Report")
    ok("and for one category", "Sub-groups" in by_group, group)
    pdf = frappe.get_print("Etham Sales Report", sr.name, print_format="Etham Sales Report", as_pdf=True)
    ok("and as a PDF", isinstance(pdf, bytes) and pdf[:4] == b"%PDF", "%d bytes" % len(pdf or b""))
    frappe.delete_doc("Etham Sales Report", sr.name, ignore_permissions=True)
    frappe.db.commit()
    print("%d/%d passed" % (sum(results), len(results)))
    if not all(results):
        raise AssertionError("shipped reports suite failed")

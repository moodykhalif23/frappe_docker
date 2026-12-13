"""A dish stays on the bill once it has gone to the kitchen: a waiter can take off a line that
was never fired, not one that was. Test sites only — it seats a check and releases the table."""
import json

import frappe
from restaurant_management import house

WAITER, PIN = "Sent Line Waiter", "4821"
results = []


def ok(name, cond, detail=""):
	results.append(bool(cond))
	print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("   [%s]" % detail) if detail else ""))


def line(item):
	rate = float(frappe.db.get_value("Item Price", {"item_code": item, "selling": 1}, "price_list_rate") or 100)
	return dict(name=None, entry_name=None, identifier=frappe.generate_hash(length=10), item_code=item,
				item_name=frappe.db.get_value("Item", item, "item_name"), qty=1, rate=rate, price_list_rate=rate,
				discount_percentage=0, discount_amount=0, stock_uom=frappe.db.get_value("Item", item, "stock_uom"),
				item_invoice=None, item_invoice_name=None, ordered_time=None, has_serial_no=0, serial_no=None,
				has_batch_no=0, batch_no=None, status="Pending", notes="")


def on_bill(order):
	return frappe.get_all("Order Entry Item", filters={"parent": order}, pluck="identifier")


def refusal(fn):
	try:
		fn()
		return ""
	except frappe.ValidationError as e:
		return str(e)


def run():
	frappe.set_user("Administrator")
	if not house.house_shift():
		house.open_day(balances=json.dumps({"Cash": 5000}))
	name = frappe.db.get_value("Restaurant Waiter", {"waiter_name": WAITER})
	waiter = frappe.get_doc("Restaurant Waiter", name) if name else frappe.get_doc(
		{"doctype": "Restaurant Waiter", "waiter_name": WAITER, "colour": "#2563eb"})
	waiter.pin, waiter.active = PIN, 1
	waiter.save(ignore_permissions=True)
	frappe.db.commit()

	table = [t["name"] for t in house.free_tables() if not str(t.get("description", "")).startswith("Delivery")][0]
	try:
		order = house.seat_walkin("Sent Line Party", 2, table, waiter=waiter.name, pin=PIN)["order"]
		doc = frappe.get_doc("Table Order", order)
		menu = frappe.db.get_value("POS Profile", {"disabled": 0}, "restaurant_menu")
		mistake, kept, moved = [line(r.item) for r in frappe.get_all(
			"Restaurant Menu Item", filters={"parent": menu, "status": 1}, fields=["item"], limit=3)]
		for entry in (mistake, kept, moved):
			doc.push_item(entry)
		frappe.db.commit()

		doc.push_item(dict(mistake, qty=0))
		frappe.db.commit()
		ok("a dish tapped by mistake comes off before it is fired", mistake["identifier"] not in on_bill(order))

		house.dispatch(order, waiter.name, pin=PIN)
		frappe.db.commit()
		doc.reload()
		fired = {r.identifier: r.status for r in doc.entry_items}
		ok("the rest has gone to the kitchen", set(fired.values()) == {"Sent"}, fired)

		said = refusal(lambda: doc.push_item(dict(kept, qty=0, status="Sent")))
		frappe.db.rollback()
		ok("a fired dish is refused when a waiter takes it off", "has gone to the kitchen" in said, said[:120])
		ok("and it is still on the bill", kept["identifier"] in on_bill(order))

		doc.reload()
		doc.update_item(dict(moved, qty=0, status="Sent"), True, False)
		frappe.db.commit()
		ok("dividing a check can still move a fired dish off it", moved["identifier"] not in on_bill(order))
	finally:
		frappe.db.rollback()
		house.release_table(table)
		frappe.db.commit()
	print("%d/%d passed" % (sum(results), len(results)))
	assert all(results)

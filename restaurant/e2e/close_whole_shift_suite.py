"""Closing the day banks every bill rung into the shift, whoever was signed in at
the pad. Test sites only — it closes the day and opens it again."""
import json
import time
import frappe
from restaurant_management import house

PASSED = []


def ok(name, cond, detail=""):
	PASSED.append(bool(cond))
	print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("   [%s]" % detail) if detail else ""))


def _free_table():
	for t in house.free_tables():
		if t.get("type", "Table") == "Table" and not str(t.get("description", "")).startswith("Delivery"):
			return t["name"]
	frappe.throw("no free table on the test floor")


def _paid_bill(user, guest):
	frappe.set_user(user)
	seat = house.seat_walkin(guest, 1, _free_table(), waiter="Amina Test", pin="1111")
	doc = frappe.get_doc("Table Order", seat["order"])
	menu = frappe.db.get_value("POS Profile", {"disabled": 0}, "restaurant_menu")
	item = frappe.get_all("Restaurant Menu Item", filters={"parent": menu, "status": 1}, fields=["item"], limit=1)[0].item
	rate = float(frappe.db.get_value("Item Price", {"item_code": item, "selling": 1}, "price_list_rate") or 100)
	doc.push_item(dict(name=None, entry_name=None, identifier=frappe.generate_hash(length=10), item_code=item,
					   item_name=frappe.db.get_value("Item", item, "item_name"), qty=1, rate=rate, price_list_rate=rate,
					   discount_percentage=0, discount_amount=0, stock_uom=frappe.db.get_value("Item", item, "stock_uom"),
					   item_invoice=None, item_invoice_name=None, ordered_time=None, has_serial_no=0, serial_no=None,
					   has_batch_no=0, batch_no=None, status="Pending", notes=""))
	frappe.db.commit()
	doc = frappe.get_doc("Table Order", seat["order"])
	doc.make_invoice({"Cash": float(doc.amount or rate)})
	frappe.db.commit()
	return frappe.db.get_value("Table Order", seat["order"], "link_invoice")


def run():
	frappe.set_user("geff@etham.co.ke")
	if house.house_shift():
		house.close_day(force=1)
		frappe.db.commit()

	frappe.set_user("cashier@etham.co.ke")
	house.open_day(balances=json.dumps({"Cash": 5000}))
	frappe.db.commit()
	opener = frappe.db.get_value("POS Opening Entry", house.house_shift()["name"], "user")

	tag = frappe.generate_hash(length=4).upper()
	own = _paid_bill("cashier@etham.co.ke", "Shift Own %s" % tag)
	other = _paid_bill("geff@etham.co.ke", "Shift Other %s" % tag)
	ok("the two bills were rung under different logins",
	   frappe.db.get_value("POS Invoice", own, "owner") == opener != frappe.db.get_value("POS Invoice", other, "owner"),
	   "%s by %s, %s by %s" % (own, opener, other, frappe.db.get_value("POS Invoice", other, "owner")))

	frappe.set_user("cashier@etham.co.ke")
	res = house.close_day(force=1)
	frappe.db.commit()
	listed = set(frappe.get_all("POS Invoice Reference", filters={"parent": res.get("closed")}, pluck="pos_invoice"))
	ok("the closing lists the opener's bill", own in listed, res.get("closed"))
	ok("and the bill another login rang into the same shift", other in listed, sorted(listed))

	for _ in range(20):
		banked = {b: frappe.db.get_value("POS Invoice", b, "consolidated_invoice") for b in (own, other)}
		if all(banked.values()):
			break
		time.sleep(1)
		frappe.db.rollback()
	ok("both bills are in the books", all(banked.values()), json.dumps(banked))

	frappe.set_user("geff@etham.co.ke")
	house.open_day(balances=json.dumps({"Cash": 5000}))
	frappe.db.commit()
	print("%d/%d passed" % (sum(PASSED), len(PASSED)))
	if not all(PASSED):
		raise AssertionError("close whole shift suite failed")

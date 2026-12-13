# Floor operations this fork adds on top of restaurant_management.

import hashlib

import frappe
from frappe.utils import get_date_str, today


@frappe.whitelist()
def house_shift(pos_profile=None):
	"""The open shift the whole floor bills into.

	erpnext validates billing against the newest open POS Opening Entry *per
	profile* (sales_invoice.validate_pos_opening_entry), so we look it up the
	same way; the stock POS check filters by session user instead and strands
	every waiter who did not open the shift behind an unusable create dialog.
	"""
	filters = {"status": "Open"}
	if pos_profile:
		filters["pos_profile"] = pos_profile

	entries = frappe.get_all(
		"POS Opening Entry",
		filters=filters,
		fields=["name", "company", "pos_profile", "period_start_date", "user"],
		order_by="period_start_date desc",
	)
	if not entries:
		return None

	shift = entries[0]
	# erpnext refuses to bill unless exactly one open entry exists, dated today.
	shift["conflicts"] = len(entries) - 1
	shift["stale"] = 0 if get_date_str(shift["period_start_date"]) == today() else 1
	return shift


def _table_busy(table, company):
	# Mirrors Restaurant Object.orders_count so "free" means what the floor shows.
	return bool(frappe.db.count("Table Order", {
		"table": table,
		"company": company,
		"show_in_pos": 1,
		"status": ["not in", ["Cancelled", "Invoiced", "Opened"]],
	}))


@frappe.whitelist()
def free_tables(covers=0, room=None, whole_table=0):
	"""Where the party can sit — whole tables, and seats left on shared ones.

	A six-top with two guests has four seats to sell; `whole_table` is for the
	host who wants the table to itself.
	"""
	covers = int(covers or 0)
	whole_table = int(whole_table or 0)
	filters = {"type": "Table"}
	if room:
		filters["room"] = room

	out = []
	for t in frappe.get_all(
		"Restaurant Object",
		filters=filters,
		fields=["name", "description", "no_of_seats", "minimum_seating", "room", "company"],
		order_by="description",
	):
		seats = table_seats(t.name, t)
		free = seats["free"]
		if whole_table and seats["occupied"]:
			continue
		# A table with no capacity recorded is still offered, but last and labelled.
		if free is not None:
			if covers and free < covers:
				continue
			if not free:
				continue
		out.append({
			"name": t.name,
			"description": seats["description"],
			"seats": seats["capacity"],
			"free": free,
			"occupied": seats["occupied"],
			"shared": bool(seats["occupied"]),
			"parties": seats["parties"],
			"room": t.room,
			"fits": bool(seats["capacity"]) and (not covers or (free or 0) >= covers),
		})

	# Empty before shared, then the tightest fit — and delivery slots last, so a
	delivery_room = frappe.db.get_single_value("Restaurant Settings", "delivery_room")
	out.sort(key=lambda t: (bool(delivery_room) and t["room"] == delivery_room, not t["fits"], t["shared"],
							t["free"] if t["free"] is not None else 9999, t["description"]))
	return out


def _walkin_customer(guest_name, contact=None):
	# Reused by exact name so regulars don't breed duplicate Customers, but the
	existing = frappe.db.get_value("Customer", {"customer_name": guest_name}, "name")
	if existing:
		return existing

	doc = frappe.new_doc("Customer")
	doc.customer_name = guest_name
	doc.customer_group = frappe.db.get_value("Customer Group", {"is_group": 0})
	doc.territory = frappe.db.get_value("Territory", {"is_group": 0})
	doc.mobile_no = contact
	doc.insert(ignore_permissions=True)
	return doc.name


@frappe.whitelist()
def seat_walkin(guest_name, covers=1, table=None, contact=None, waiter=None, address=None, token=None, pin=None):
	"""Seat a walk-in: a name goes in, a party is seated on a table.

	The stock check-in demands an existing Customer and a reservation window,
	which is backwards for the walk-in that is most of a restaurant's service.
	"""
	guest_name = (guest_name or "").strip()
	if not guest_name:
		frappe.throw(frappe._("A guest name is required"))
	if not table:
		frappe.throw(frappe._("Pick a table"))
	# A closed counter seats nobody: the kitchen must never cook what cannot bill.
	if not house_shift():
		frappe.throw(frappe._("The counter is closed. Open the day before seating guests."))

	# Every seating is somebody's: the party carries the waiter who took it, and
	if not waiter:
		frappe.throw(frappe._("Sign in as a waiter first — the guests you seat are yours."))
	_authorised(waiter, pin, token)

	obj = frappe.db.get_value("Restaurant Object", table, ["name", "room", "company"], as_dict=True)
	if not obj:
		frappe.throw(frappe._("That table no longer exists"))
	_seats_or_throw(obj.name, covers)

	now = frappe.utils.now_datetime()
	booking = frappe.get_doc({
		"doctype": "Restaurant Booking",
		"customer": _walkin_customer(guest_name, contact),
		"contact_number": contact,
		"no_of_people": int(covers or 1),
		"reservation_time": now,
		"reservation_end_time": frappe.utils.add_to_date(now, hours=2),
		"table": obj.name,
		"status": "Open",
		"seated_at": now,
		"company": obj.company,
	})
	if waiter and frappe.db.has_column("Restaurant Booking", "waiter"):
		booking.waiter = waiter
	booking.insert(ignore_permissions=True)

	# The pad refuses to open an order until the table carries a customer; on a
	frappe.db.set_value("Restaurant Object", obj.name, "customer", booking.customer)
	frappe.db.commit()

	order = _open_check(booking, obj)

	# A check seated in the Delivery room is a delivery: the kitchen ticket shows
	if order and obj.room and obj.room == frappe.db.get_single_value("Restaurant Settings", "delivery_room"):
		where = " · ".join(x for x in ((address or "").strip(), (contact or "").strip()) if x)
		frappe.db.set_value("Table Order", order, {"is_delivery": 1, "delivery_notes": where or None,
												 "charge_amount": _delivery_fee().default_rate or 0},
							update_modified=False)
		frappe.db.commit()

	return {"booking": booking.name, "customer": booking.customer, "table": obj.name,
			"room": obj.room, "order": order, "seats": table_seats(obj.name)}


WAITER_FIELD = {"fieldname": "waiter", "fieldtype": "Link", "options": "Restaurant Waiter", "label": "Waiter"}
SEATED_FIELD = {"fieldname": "seated_at", "fieldtype": "Datetime", "label": "Seated At", "read_only": 1}
LEFT_FIELD = {"fieldname": "left_at", "fieldtype": "Datetime", "label": "Left At", "read_only": 1}
# Hidden, not merely read-only: the machine sets it, and a visible read-only
BOOKING_FIELD = {"fieldname": "booking", "fieldtype": "Link", "options": "Restaurant Booking",
				 "label": "Party", "read_only": 1, "hidden": 1, "no_copy": 1}
# How a bill was settled, summarised out of the payments child table so the invoice
PAID_BY_FIELD = {"fieldname": "rm_paid_by", "fieldtype": "Data", "label": "Paid By",
				 "read_only": 1, "no_copy": 1, "in_list_view": 1, "in_standard_filter": 1,
				 "search_index": 1}

UNPAID_FIELD = {"fieldname": "rm_unpaid_at_close", "fieldtype": "Currency",
				"label": "Unpaid At Close", "read_only": 1, "no_copy": 1}
UNPAID_N_FIELD = {"fieldname": "rm_unpaid_checks", "fieldtype": "Int",
				  "label": "Unpaid Checks", "read_only": 1, "no_copy": 1}
UNPAID_LIST_FIELD = {"fieldname": "rm_unpaid_list", "fieldtype": "Small Text",
					 "label": "Unpaid Detail", "read_only": 1, "no_copy": 1}
# Checks seated in this room are deliveries: flagged for the kitchen, fee added.
DELIVERY_ROOM_FIELD = {"fieldname": "delivery_room", "fieldtype": "Link", "options": "Restaurant Object",
					   "label": "Delivery Room"}
# How long a tapped PIN stays good on a shared tablet before the next seat or
RECHECK_FIELD = {"fieldname": "waiter_recheck_seconds", "fieldtype": "Int", "label": "Waiter PIN Recheck (seconds)",
				 "default": "90", "description": "A waiter's PIN is asked again for a seat or an order after this many seconds. Blank = 90; 1 = every time."}

# rm_unsent_at_payment: what to do, at the moment a bill is paid, with lines the
# kitchen was never told about. Default is the option that cannot raise a ticket
# for food already on the table; see TableOrder._rm_settle_unsent for the
# measurements behind that choice.
# rm_bill_payment: what the guest is told about paying, printed on the customer
# bill. M-Pesa is 354 of the last 446 payments here and the bill carried no way
# to pay at all. Content lives in the database because it is the owner's to
# change and must survive a deploy; the layout stays in the template, because a
# broken template means no bill prints on a live till.
# rm_bill_payment: the till number gets its OWN field rather than a line of free
# text, because it has to be rendered big and bold and a free-text block cannot
# single one line out. M-Pesa is 354 of the last 446 payments here.
BILL_TILL_FIELD = {
	"fieldname": "rm_bill_till_number", "fieldtype": "Data",
	"label": "M-Pesa Buy Goods Till (printed large on the customer bill)",
	"description": ("Just the digits, e.g. 746775. Printed under the total in large bold type "
					"with the heading M-PESA BUY GOODS TILL. Blank prints nothing. "
					"Customer bill only — never a kitchen ticket.")
}


BILL_PAYMENT_FIELD = {
	"fieldname": "rm_bill_payment_details", "fieldtype": "Small Text",
	"label": "How to pay (printed on the customer bill)",
	"description": ("Printed under the total on the CUSTOMER BILL only — never on a kitchen "
					"ticket. One line each, e.g. 'M-PESA Paybill 247247' then "
					"'Account: your table number'. Leave blank to print nothing.")
}


UNSENT_AT_PAYMENT_FIELD = {
	"fieldname": "rm_unsent_at_payment", "fieldtype": "Select",
	"label": "Unsent items, at payment",
	"options": "Record as served\nSend to kitchen\nLeave as is",
	"default": "Record as served",
	"description": ("Record as served: close them quietly so reports stop showing them as pending — "
					"no ticket is raised for food already eaten. Send to kitchen: fire them for real, "
					"right for counter service, a re-cook instruction for dine-in. "
					"Leave as is: do nothing. The cashier is told the count either way.")
}

# rm_kot_rounds: which trip to the kitchen a dish went out on. Stamped by
# TableOrder.send under a row lock; the board groups by it so each fire is its
# own ticket and the chef's progress lives on the dishes, not on the check.
# no_copy: a duplicated or amended order has not been to the kitchen.
KOT_ROUND_FIELD = {"fieldname": "kot_round", "fieldtype": "Int", "label": "KOT Round",
				   "read_only": 1, "no_copy": 1, "default": "0",
				   "description": "0 = fired before rounds were kept, or not yet fired."}
# The kill switch, per production centre. Off and the board draws exactly one
# card per check as it always did — but progress still lives on the dishes, so
# turning it off does NOT bring back the bug where an addition un-did the round
# before it.
KOT_ROUNDS_FIELD = {"fieldname": "kot_rounds", "fieldtype": "Check", "default": "1",
					"label": "A ticket per fired round",
					"description": "Each trip to the kitchen appears as its own ticket on this board."}

# Made on the live site first (29 Sep 2026) and kept here so a fresh site has them.
COMMISSION_FIELD = {"fieldname": "rm_waiter_commission_pct", "fieldtype": "Percent",
					"label": "Waiter Commission (%)",
					"description": ("Printed on the daily (closing) report as each waiter's share of their "
									"sales. Set 0 to hide the column.")}
KITCHEN_PRINT_FIELD = {"fieldname": "rm_print_kitchen_on_send", "fieldtype": "Check", "default": "1",
					   "label": "Print kitchen ticket on Send",
					   "description": ("When a waiter presses Order, print the kitchen ticket for that round on "
									   "the station that sent it (the till). Untick to stop auto-printing "
									   "without a redeploy.")}

# rm_till_withdrawals: where a withdrawal's journal entry sends the money. The
# till side is the Mode of Payment's own account; these are the other side.
TW_SECTION = {"fieldname": "rm_tw_section", "fieldtype": "Section Break", "label": "Till withdrawals",
			  "description": ("Money an owner takes out of the M-Pesa till or the cash drawer, recorded at "
							  "/till-withdrawal or with the till's Withdrawal button.")}
TW_DRAWINGS_FIELD = {"fieldname": "rm_tw_drawings_account", "fieldtype": "Link", "options": "Account",
					 "label": "Owner withdrawals go to",
					 "description": "Usually an equity account such as Owner's Drawings."}
TW_BANK_FIELD = {"fieldname": "rm_tw_bank_account", "fieldtype": "Link", "options": "Account",
				 "label": "Bank settlements go to",
				 "description": "The bank account a till is swept into. Blank hides Bank settlement."}
TW_CHARGES_FIELD = {"fieldname": "rm_tw_charges_account", "fieldtype": "Link", "options": "Account",
					"label": "Safaricom charges go to", "description": "An expense account, e.g. Bank Charges."}
# on each closing row: what was recorded as withdrawn, already off Expected Amount
WITHDRAWN_FIELD = {"fieldname": "rm_withdrawn", "fieldtype": "Currency", "label": "Withdrawn",
				   "read_only": 1, "in_list_view": 1,
				   "description": "Till Withdrawals recorded in the shift, already taken off Expected Amount."}


def _ensure_procurement():
	"""Reordering out of the box: supplier shelves ready to fill, and stock that
	asks to be re-bought the moment an ingredient dips below its reorder level."""
	root = (frappe.db.exists("Supplier Group", "All Supplier Groups") and "All Supplier Groups") \
		or frappe.db.get_value("Supplier Group", {"is_group": 1}, "name")
	for group in ("Produce", "Butchery & Meat", "Dairy", "Dry Goods", "Beverages",
				  "Gas & Fuel", "Packaging", "Services"):
		if root and not frappe.db.exists("Supplier Group", group):
			frappe.get_doc({"doctype": "Supplier Group", "supplier_group_name": group,
							"parent_supplier_group": root}).insert(ignore_permissions=True)

	# erpnext's scheduler raises a Material Request when stock hits reorder level
	frappe.db.set_single_value("Stock Settings", "auto_indent", 1)
	# suppliers named by their name, and no order/receipt demanded before a bill
	frappe.db.set_single_value("Buying Settings", "supp_master_name", "Supplier Name")
	frappe.db.set_single_value("Buying Settings", "po_required", "No")
	frappe.db.set_single_value("Buying Settings", "pr_required", "No")



def _delivery_fee():
	"""The admin's delivery fee: one RM Delivery Charges record per company."""
	company = frappe.defaults.get_global_default("company")
	row = frappe.db.get_value("RM Delivery Charges", {"company": company, "disabled": 0},
							  ["name", "default_rate", "shipping_account", "cost_center"], as_dict=True)
	return row or frappe._dict(name=None, default_rate=0, shipping_account=None, cost_center=None)


def _ensure_delivery():
	"""Deliveries out of the box: a Delivery room with slots, an income account
	for the fee, and one fee record the admin edits — nothing hard-coded."""
	company = frappe.defaults.get_global_default("company")
	if not company:
		return
	abbr = frappe.db.get_value("Company", company, "abbr")

	account = "Delivery Charges - %s" % abbr
	if not frappe.db.exists("Account", account):
		parent = frappe.db.get_value("Account", {"company": company, "is_group": 1,
												  "account_name": "Direct Income"}, "name") \
			or frappe.db.get_value("Account", {"company": company, "is_group": 1, "root_type": "Income"}, "name")
		if parent:
			frappe.get_doc({"doctype": "Account", "account_name": "Delivery Charges", "company": company,
							"parent_account": parent, "account_type": "Income Account",
							"root_type": "Income"}).insert(ignore_permissions=True)

	if not frappe.db.exists("RM Delivery Charges", {"company": company}):
		frappe.get_doc({"doctype": "RM Delivery Charges", "company": company, "default_rate": 0,
						"shipping_account": account if frappe.db.exists("Account", account) else None,
						"cost_center": frappe.db.get_value("Company", company, "cost_center"),
						}).insert(ignore_permissions=True)

	room = frappe.db.get_single_value("Restaurant Settings", "delivery_room")
	if room and frappe.db.exists("Restaurant Object", room):
		return
	room = frappe.db.get_value("Restaurant Object", {"type": "Room", "description": "Delivery"}, "name")
	if not room:
		doc = frappe.get_doc({"doctype": "Restaurant Object", "type": "Room", "description": "Delivery",
							  "company": company})
		doc.flags.ignore_permissions = True
		doc.insert(ignore_permissions=True)
		room = doc.name
		for i in range(3):
			slot = frappe.get_doc({"doctype": "Restaurant Object", "type": "Table", "room": room,
								   "description": "Delivery %d" % (i + 1), "no_of_seats": 4, "shape": "Square",
								   "color": "#505a62", "company": company,
								   "data_style": '{"x":"%d","y":"90","z-index":"%d","width":"200px","height":"130px"}'
								   % (60 + i * 260, 60 + i)})
			slot.flags.ignore_permissions = True
			slot.insert(ignore_permissions=True)
	frappe.db.set_single_value("Restaurant Settings", "delivery_room", room)


@frappe.whitelist()
def asset_version():
	"""What the page's scripts are stamped with right now. frappe only reloads a
	tab when its own version changes; a redeploy of the patch layer bumps this."""
	import os
	path = frappe.get_site_path("..", "assets", "assets.json")
	try:
		return str(os.path.getmtime(path))
	except OSError:
		return None


def _ensure_readable_merge_log_names():
	"""Upstream leaves POS Invoice Merge Log unnamed, so frappe falls back to a
	random hash and the day-close list reads as gibberish. Give it a series like
	every other document. Only new logs are affected: the doctype forbids rename."""
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter
	wanted = "POS-MRG-.YYYY.-.#####"
	current = frappe.db.get_value("Property Setter",
								  {"doc_type": "POS Invoice Merge Log", "property": "autoname"}, "value")
	if current == wanted:
		return
	make_property_setter("POS Invoice Merge Log", None, "autoname", wanted, "Data",
						 for_doctype=True, validate_fields_for_doctype=False)


def refuse_delete(doc, method=None):
	"""Cancel voids a document and leaves the record; delete erases it."""
	# Only the e2e teardowns set this, and only to clear their own ZZ Test data
	if frappe.flags.get("rm_test_teardown"):
		return
	if doc.doctype in ("POS Invoice", "Sales Invoice", "POS Closing Entry"):
		frappe.throw(frappe._(
			"A {0} cannot be deleted — cancel it instead. Deleting erases the sale and"
			" re-issues its number to the next bill, which no audit can follow.").format(
			frappe._(doc.doctype)))
	if doc.doctype == "Table Order":
		# Unsent lines are a scratchpad; a fired line is food the kitchen cooked
		fired = frappe.db.count("Order Entry Item", {"parent": doc.name, "qty": [">", 0],
													 "status": ["not in", ["Pending", "Attending"]]})
		if fired:
			frappe.throw(frappe._(
				"This check has {0} item(s) already sent to the kitchen. Use Release on the floor,"
				" which voids it and keeps the record — deleting hides food that was cooked.").format(fired))


def menu_sells_without_stock(menu=None):
	"""A dish on the menu is sold as a recipe, never from stock: the Item form's
	default (Maintain Stock on) makes the till refuse it with nothing in the
	warehouse. Switch such items to non-stock — unless stock ever moved for them."""
	menus = [menu] if menu else [r.name for r in frappe.get_all("Restaurant Menu")]
	if not menus:
		return []
	items = [r.item for r in frappe.get_all("Restaurant Menu Item", filters={"parent": ["in", menus]}, fields=["item"])]
	if not items:
		return []
	flipped = []
	for it in frappe.get_all("Item", filters={"name": ["in", items], "is_stock_item": 1}, fields=["name", "item_name"]):
		if frappe.db.count("Stock Ledger Entry", {"item_code": it.name, "is_cancelled": 0}):
			continue
		doc = frappe.get_doc("Item", it.name)
		doc.is_stock_item = 0
		doc.flags.ignore_permissions = True
		doc.save()
		flipped.append(it.item_name or it.name)
	if flipped and getattr(frappe.local, "request", None):
		frappe.msgprint(frappe._("Now sold as dishes, not from stock: {0}").format(", ".join(flipped)),
						indicator="blue", alert=True)
	return flipped


def menu_sells_without_stock_hook(doc, method=None):
	try:
		menu_sells_without_stock(doc.name)
	except Exception:
		frappe.log_error(title="menu sells without stock")


def _shift_floats(shift):
	"""What each mode held at opening — cash counted into the drawer, M-Pesa the till
	balance. erpnext leaves opening_amount at zero, so without this a real count reads as
	an overage; only a mode the cashier actually counts gets a difference written."""
	return {r.mode_of_payment: frappe.utils.flt(r.opening_amount)
			for r in (shift.get("balance_details") or [])}


def _till_withdrawn(company, mode, start, end=None):
	"""rm_till_withdrawals: recorded withdrawals from one till in a window, (total, rows)."""
	try:
		from restaurant_management.restaurant_management.doctype.till_withdrawal.till_withdrawal import (
			withdrawn_between,
		)
	except ImportError:
		return 0.0, []
	return withdrawn_between(company, mode, start, end)


def _till_spent(company, mode, start, end=None):
	"""rm_kitchen_stock: purchases paid from one till since start, (total, rows)."""
	if not frappe.db.has_column("Purchase Invoice", "rm_till_purchase"):
		return 0.0, []
	when = ["between", [start, end]] if end else [">=", start]
	rows = frappe.get_all("Purchase Invoice", filters={"docstatus": 1, "company": company, "rm_till_purchase": 1,
													   "mode_of_payment": mode, "creation": when},
						  fields=["name", "grand_total", "creation", "remarks"], order_by="creation")
	return sum(frappe.utils.flt(r.grand_total) for r in rows), rows


def _record_counted_drawer(closing, counted):
	"""Write what the drawer actually held, so the difference means something."""
	if isinstance(counted, str):
		counted = frappe.parse_json(counted or "{}")
	# a blank is "not counted", never zero: zero would assert a shortfall nobody measured
	counted = {str(k): frappe.utils.flt(v) for k, v in (counted or {}).items() if v not in (None, "")}
	if not counted:
		return
	shift = frappe.get_doc("POS Opening Entry", closing.pos_opening_entry)
	floats = _shift_floats(shift)
	rows = {r.mode_of_payment: r for r in closing.get("payment_reconciliation") or []}
	# a mode with a float but no sales gets no row from erpnext, so nobody counts it
	for mode in counted:
		if mode not in rows and mode in floats:
			rows[mode] = closing.append("payment_reconciliation", {"mode_of_payment": mode})
	for mode, row in rows.items():
		# a mode nobody counted keeps erpnext's row: never assert an unmeasured shortfall
		if mode not in counted:
			continue
		sales = frappe.utils.flt(row.expected_amount)
		row.opening_amount = floats.get(mode, 0.0)
		# rm_till_withdrawals: money an owner recorded taking out is not a shortfall
		withdrawn = _till_withdrawn(closing.company, mode, shift.period_start_date)[0]
		row.rm_withdrawn = withdrawn
		# rm_kitchen_stock: so is what was paid out of it for the kitchen
		spent = _till_spent(closing.company, mode, shift.period_start_date)[0]
		row.rm_spent = spent
		row.expected_amount = sales + row.opening_amount - withdrawn - spent
		row.closing_amount = counted[mode]
		row.difference = frappe.utils.flt(row.closing_amount) - frappe.utils.flt(row.expected_amount)


@frappe.whitelist()
def day_float(pos_profile=None):
	"""What the till should hold per mode, for the close dialog to ask against."""
	shift = _open_shift_doc(pos_profile)
	if not shift:
		return []
	from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
		make_closing_entry_from_opening,
	)
	draft = make_closing_entry_from_opening(shift)
	sales = {r.mode_of_payment: frappe.utils.flt(r.expected_amount)
			 for r in (draft.get("payment_reconciliation") or [])}
	floats = _shift_floats(shift)
	modes = list(floats) + [m for m in sales if m not in floats]
	cash = {m.name for m in frappe.get_all("Mode of Payment", filters={"type": "Cash"}, fields=["name"])}
	out = []
	for m in modes:
		# rm_till_withdrawals: the dialog asks against what the till should hold NOW
		withdrawn, rows = _till_withdrawn(shift.company, m, shift.period_start_date)
		spent, bought = _till_spent(shift.company, m, shift.period_start_date)  # rm_kitchen_stock
		opening, sold = floats.get(m, 0.0), sales.get(m, 0.0)
		out.append({"mode_of_payment": m, "opening": opening, "sales": sold, "withdrawn": withdrawn,
					"withdrawals": [{"reference": r.reference, "purpose": r.purpose,
									 "amount": frappe.utils.flt(r.amount) + frappe.utils.flt(r.transaction_cost),
									 "at": frappe.utils.format_datetime(r.withdrawn_at, "HH:mm")} for r in rows],
					"spent": spent,
					"purchases": [{"name": r.name, "amount": frappe.utils.flt(r.grand_total), "note": r.remarks or "",
								   "at": frappe.utils.format_datetime(r.creation, "HH:mm")} for r in bought],
					"expected": opening + sold - withdrawn - spent, "is_cash": m in cash})
	return out


@frappe.whitelist()
def waiter_policy():
	"""How long a tapped PIN stays good on a shared tablet."""
	# a fresh Int field on a Single reads 0, so blank/0 means the default; 1 asks every time
	seconds = frappe.db.get_single_value("Restaurant Settings", "waiter_recheck_seconds")
	return {"recheck_seconds": int(seconds) if seconds else 90}


@frappe.whitelist()
def dispatch(order, waiter, token=None, pin=None):
	"""Fire a check's unsent lines to the kitchen — as a named waiter.

	The seater owns the check; whoever fires each line owns the line. Both are
	recorded, and the timeline says who fired what, from which station."""
	who = _authorised(waiter, pin, token)
	doc = frappe.get_doc("Table Order", order)
	if not frappe.has_permission("Table Order", "write", doc):
		frappe.throw(frappe._("You cannot fire orders on this check"), frappe.PermissionError)
	lines = frappe.get_all("Order Entry Item", filters={"parent": order, "status": "Attending"},
						   fields=["name", "item_name", "qty", "rate"])
	if not lines:
		frappe.throw(frappe._("Nothing new to send"))
	if frappe.db.has_column("Order Entry Item", "waiter"):
		for line in lines:
			frappe.db.set_value("Order Entry Item", line.name, "waiter", who.name, update_modified=False)
	total = sum((line.qty or 0) * (line.rate or 0) for line in lines)
	doc.add_comment("Comment", frappe._("{0} fired {1} line(s) worth {2} from {3}").format(
		who.waiter_name, len(lines), frappe.utils.fmt_money(total), frappe.session.user))
	return doc.send


@frappe.whitelist()
def delivery_room():
	"""Which room means 'delivery', and today's fee — for the seat dialog."""
	return {"room": frappe.db.get_single_value("Restaurant Settings", "delivery_room"),
			"fee": _delivery_fee().default_rate}


def _ensure_receipt_format():
	"""A receipt that prints clean: browsers draw their URL header in the page
	margin, so a zero-margin format leaves the paper showing only the bill."""
	name = "Etham Receipt"
	if frappe.db.exists("Print Format", name):
		# the template itself is the guard: an edit always reaches the stored record
		if (frappe.db.get_value("Print Format", name, "html") or "").strip() != _COMPACT_RECEIPT.strip():
			frappe.db.set_value("Print Format", name, {
				"html": _COMPACT_RECEIPT, "custom_format": 1, "font_size": 9,
				"pdf_generator": "wkhtmltopdf", "disabled": 0}, update_modified=False)
		return name

	frappe.get_doc({
		"doctype": "Print Format", "name": name, "doc_type": "POS Invoice",
		"module": "Accounts", "print_format_type": "Jinja", "standard": "No",
		"pdf_generator": "wkhtmltopdf", "disabled": 0, "font_size": 9, "custom_format": 1,
		"html": _COMPACT_RECEIPT,
	}).insert(ignore_permissions=True)
	return name


# erpnext's receipt prints one "Paid Amount"; the till needs each mode and, for
_RECEIPT_ROWS_MARK = "rm_payment_rows"
_RECEIPT_ROWS_ANCHOR = "{%- if doc.change_amount -%}"
_RECEIPT_ROWS = """{#- rm_payment_rows -#}
		{%- for p in doc.payments if p.amount -%}
		<tr>
			<td class="text-right" style="width: 75%">
				{{ p.mode_of_payment }}{% if p.reference_no %} · <b>{{ p.reference_no }}</b>{% endif %}
			</td>
			<td class="text-right">
				{{ frappe.format(p.amount, {"fieldtype": "Currency", "options": "currency"}, doc) }}
			</td>
		</tr>
		{%- endfor -%}
		"""


def _receipt_with_payment_rows(html):
	if _RECEIPT_ROWS_MARK in html or _RECEIPT_ROWS_ANCHOR not in html:
		return html
	return html.replace(_RECEIPT_ROWS_ANCHOR, _RECEIPT_ROWS + _RECEIPT_ROWS_ANCHOR, 1)


# A Posiflex till prints an 80mm roll: the paper is the page, so the format
# Item left, qty centre, amount right, and nothing that costs paper. The marker is
# versioned so a later bake replaces the previous bake's receipt instead of keeping it.
_RECEIPT_BUILD = "rm_receipt_v5"
# rm_receipt_80mm_auto: page `80mm auto` + text centred under the 72mm head, proven on the
# till's CT-S300 (see restaurant/patches/receipt_80mm_auto.py). The note inside
# the template that Chrome ignores `auto` does not hold on the till: under kiosk
# Chrome the CITIZEN driver has no media matching a computed height, so Chrome
# falls back to its 3.27 m roll and prints metres of blank paper, while `auto`
# sizes to the roll and cuts. The template is byte-identical to the live
# receipt, so a deploy leaves the stored record alone.
_COMPACT_RECEIPT = """<!-- rm_receipt_v5 -->
<style>
  html, body { width: 80mm; margin: 0; box-sizing: border-box }
  *, *::before, *::after { box-sizing: inherit }
  .print-format { width: 80mm; box-sizing: border-box; padding: 2mm 3mm; font-size: 9pt; line-height: 1.15;
                  font-family: -apple-system, "Segoe UI", Roboto, sans-serif }
  .rm-r table { width: 100%; border-collapse: collapse; table-layout: fixed }
  {#- frappe's own table CSS puts 10px on every cell, which doubles the height of
      the slip; the day report already had to say this louder than that. -#}
  .print-format .rm-r td, .rm-r td, .rm-r th { padding: 0.4mm 0 !important; vertical-align: top;
    border: 0 !important; line-height: 1.2 !important }
  .print-format .letter-head, .letter-head, #header-html, #footer-html { display: none !important }
  @media print {
    .page-break, .print-format .page-break { page-break-after: auto !important;
      break-after: auto !important; min-height: 0 !important; margin: 0 !important }
    html, body { height: auto !important; min-height: 0 !important }
  }
  .rm-r .hd { text-align: center; margin-bottom: 1mm }
  .rm-r .hd .nm { font-size: 12pt; font-weight: 700; letter-spacing: .3px }
  .rm-r .meta td { font-size: 8pt }
  .rm-r hr { border: 0; border-top: 1px dashed #000; margin: 1mm 0 }
  .rm-r .it { width: 66% }
  .rm-r .qt { width: 10%; text-align: center }
  .rm-r .am { width: 24%; text-align: right; white-space: nowrap }
  .rm-r .hdr td { font-size: 7.5pt; text-transform: uppercase; letter-spacing: .4px }
  .rm-r .tot td { font-weight: 700; font-size: 10pt }
  .rm-r .ft { text-align: center; font-size: 8pt; margin-top: 1.5mm }
  @media screen { .print-format { margin: 0 auto } }

/* rm_printable_72mm (v2, centred): the CT-S300's 72mm print head sits in the MIDDLE of the 80mm roll, about 4-76mm,
   so text is kept to 6-74mm: centred under the head with 2mm to spare each side. v1 pinned a 72mm box to the paper's
   left edge, which put the first letter of every line outside the head. Text width is still 68mm, so nothing reflows. */
.print-format{width:80mm !important;max-width:80mm !important;box-sizing:border-box !important;margin:0 !important;padding-left:6mm !important;padding-right:6mm !important}
.rm-o table,.print-format table{width:100% !important}
/* the date+time and the waiter/guest cells sat in the 24% amount column with nowrap and ran past the text edge */
.rm-r .meta td.am{width:46%}
.rm-r .am{width:30%}
.rm-r .it{width:60%}
.rm-r td{overflow-wrap:anywhere}
</style>
{#- an explicit page height: Chrome ignores `auto` and would feed a Letter page per
    bill. Fitted across eight bill shapes, 1 to 25 dishes: 4.49mm a printed row over
    an 18.7mm frame, rounded up for the till's own fonts. A dish name too long for
    the item column wraps, so it is counted as the extra row it draws - miss one and
    the slip spills onto a whole second page. -#}
{%- set _wrapped = [] -%}
{%- for i in doc.items if (i.item_name | length) > 28 -%}
  {%- set _ = _wrapped.append(((i.item_name | length) - 1) // 28) -%}
{%- endfor -%}
{%- set _rows = 6 + (doc.items | length) + (doc.payments | selectattr("amount") | list | length)
				  + (2 if doc.total_taxes_and_charges else 0) + (1 if doc.change_amount else 0)
				  + (_wrapped | sum) -%}
<style>@page { size: 80mm auto; margin: 0 }</style>
<div class="rm-r">
  <div class="hd">
    <div class="nm">{{ doc.company }}</div>
    {%- set addr = frappe.db.get_value("Company", doc.company, "phone_no") -%}
    {%- if addr %}<div>{{ addr }}</div>{% endif -%}
  </div>
  <hr>
  <table class="meta">
    <tr><td>{{ doc.name }}</td>
        <td class="am">{{ frappe.utils.formatdate(doc.posting_date, "dd/MM/yy") }} {{ frappe.utils.format_time(doc.posting_time, "HH:mm") }}</td></tr>
    {%- if doc.get("waiter") or doc.get("customer") %}
    <tr><td>{{ doc.get("waiter") or "" }}</td><td class="am">{{ doc.get("customer") or "" }}</td></tr>
    {%- endif %}
  </table>
  <hr>
  <table>
    <tr class="hdr"><td class="it">Item</td><td class="qt">Qty</td><td class="am">Amount</td></tr>
    {%- for i in doc.items %}
    <tr>
      <td class="it">{{ i.item_name }}</td>
      <td class="qt">{{ i.qty | int if i.qty == i.qty | int else i.qty }}</td>
      <td class="am">{{ "%.2f" | format(i.amount) }}</td>
    </tr>
    {%- endfor %}
  </table>
  <hr>
  <table>
    {%- if doc.total_taxes_and_charges %}
    <tr><td>Subtotal</td><td class="am">{{ "%.2f" | format(doc.net_total) }}</td></tr>
    <tr><td>Tax</td><td class="am">{{ "%.2f" | format(doc.total_taxes_and_charges) }}</td></tr>
    {%- endif %}
    <tr class="tot"><td>TOTAL</td><td class="am">{{ "%.2f" | format(doc.grand_total) }}</td></tr>
    {%- for p in doc.payments if p.amount %}
    <tr><td>{{ p.mode_of_payment }}{% if p.reference_no %} {{ p.reference_no }}{% endif %}</td>
        <td class="am">{{ "%.2f" | format(p.amount) }}</td></tr>
    {%- endfor %}
    {%- if doc.change_amount %}
    <tr><td>Change</td><td class="am">{{ "%.2f" | format(doc.change_amount) }}</td></tr>
    {%- endif %}
  </table>
  <hr>
  <div class="ft">Thank you</div>
</div>
"""

_THERMAL_CSS = """<style>
  @page { size: 80mm auto; margin: 0 }
  html, body { width: 80mm; margin: 0 }
  .print-format { width: 80mm; padding: 3mm 4mm; font-size: 11pt; line-height: 1.35 }
  .print-format table { width: 100%; border-collapse: collapse }
  .print-format td, .print-format th { padding: 1mm 0 }
  .letter-head img { max-width: 26mm; height: auto }
  @media screen { .print-format { margin: 0 auto } }
</style>
"""


_DAY_REPORT_BUILD = "rm_day_report_v1"
_DAY_REPORT_HTML = """<!-- rm_day_report_v1 -->
<style>
  html, body { width: 80mm; margin: 0; padding: 0; background: #fff; box-sizing: border-box }
  *, *::before, *::after { box-sizing: inherit }
  .print-format { width: 80mm; box-sizing: border-box; margin: 0; padding: 2mm 4mm 0; font-size: 9pt; line-height: 1.2;
    color: #000; background: #fff; font-variant-numeric: tabular-nums;
    font-family: -apple-system, "Segoe UI", Roboto, Arial, sans-serif }
  @media screen { .print-format { margin: 0 auto } }
  @media print {
    .page-break, .print-format .page-break { page-break-after: auto !important;
      break-after: auto !important; min-height: 0 !important; margin: 0 !important }
    html, body { height: auto !important; min-height: 0 !important }
  }
  .print-format .letter-head, .letter-head, #header-html, #footer-html { display: none !important }
  .rm-d table { width: 100%; border-collapse: collapse; table-layout: fixed }
  .print-format .rm-d td, .rm-d td { padding: .45mm 0 !important; vertical-align: top;
    border: 0 !important; line-height: 1.2 !important }
  .rm-d hr { height: 0; border: 0; border-top: 1px dashed #000; margin: 1.2mm 0 }
  .rm-d .nm { font-size: 12pt; font-weight: 700; text-align: center; letter-spacing: .3px }
  .rm-d .ttl { font-size: 8pt; text-align: center; text-transform: uppercase; letter-spacing: 1px }
  .rm-d .sec { font-size: 7.5pt; text-transform: uppercase; letter-spacing: .5px; font-weight: 700 }
  .rm-d .r { text-align: right; white-space: nowrap }
  .rm-d .lbl { width: 52% }
  .rm-d .big td { font-size: 11pt; font-weight: 700; padding-top: .8mm !important }
  .rm-d .sm { font-size: 7.5pt }
  .rm-d .ft { text-align: center; font-size: 7.5pt; margin-top: 2mm }
  .rm-d .tail { height: 6mm }
</style>
{%- macro money(v) -%}{{ "%.2f" | format(v | float) }}{%- endmacro -%}
{%- set rows = doc.get("payment_reconciliation") or [] -%}
{#- Chrome discards `size: 80mm auto` and falls back to Letter, feeding 279mm of roll
    for 160mm of slip. Give it an explicit height, counted off the rows below:
    5 meta + (modes+2) opened + (modes+4) sales + (modes+2) counted + unpaid + 1 total.
    Measured: content is about 40mm + 4.37mm a row, and the wrapper adds ~11mm
    below it before the page ends. -#}
{#- an unpaid check draws about 1.65 rows: the table and the guest wrap once in
    the label column. Measured from one check to twenty. -#}
{%- set _unpaid_n = doc.get("rm_unpaid_checks") | int -%}
{%- set _lines = 14 + 3 * (rows | length) + (2 if not _unpaid_n else 2 + (33 * _unpaid_n) // 20) -%}
<style>@page { size: 80mm {{ 51 + (9 * _lines) // 2 }}mm; margin: 0 }</style>
{%- set ns = namespace(open_total=0, sales_total=0, counted_total=0, diff_total=0) -%}
{%- for r in rows -%}
  {%- set ns.open_total = ns.open_total + (r.opening_amount | float) -%}
  {%- set ns.sales_total = ns.sales_total + (r.expected_amount | float) - (r.opening_amount | float) -%}
  {%- set ns.counted_total = ns.counted_total + (r.closing_amount | float) -%}
  {%- set ns.diff_total = ns.diff_total + (r.difference | float) -%}
{%- endfor -%}
<div class="rm-d">
  <div class="nm">{{ doc.company }}</div>
  <div class="ttl">Day Report</div>
  <hr>
  <table>
    <tr><td class="lbl">Date</td><td class="r">{{ frappe.utils.formatdate(doc.posting_date, "dd/MM/yyyy") }}</td></tr>
    <tr><td class="lbl">Opened</td><td class="r">{{ frappe.utils.format_datetime(doc.period_start_date, "dd/MM HH:mm") }}</td></tr>
    <tr><td class="lbl">Closed</td><td class="r">{{ frappe.utils.format_datetime(doc.period_end_date, "dd/MM HH:mm") }}</td></tr>
    <tr><td class="lbl">Cashier</td><td class="r">{{ doc.user }}</td></tr>
    <tr><td class="lbl sm">Shift</td><td class="r sm">{{ doc.name }}</td></tr>
  </table>
  <hr>
  <table>
    <tr><td colspan="2" class="sec">Opened with</td></tr>
    {%- for r in rows %}
    <tr><td class="lbl">{{ r.mode_of_payment }}</td><td class="r">{{ money(r.opening_amount) }}</td></tr>
    {%- endfor %}
    <tr><td class="lbl sm">Total on hand</td><td class="r sm">{{ money(ns.open_total) }}</td></tr>
  </table>
  <hr>
  <table>
    <tr><td colspan="2" class="sec">Sales taken</td></tr>
    {%- for r in rows %}
    <tr><td class="lbl">{{ r.mode_of_payment }}</td>
        <td class="r">{{ money((r.expected_amount | float) - (r.opening_amount | float)) }}</td></tr>
    {%- endfor %}
    <tr class="big"><td class="lbl">TOTAL SALES</td><td class="r">{{ money(doc.grand_total) }}</td></tr>
    <tr><td class="lbl sm">Bills</td><td class="r sm">{{ (doc.get("pos_transactions") or []) | length }}</td></tr>
    <tr><td class="lbl sm">Items</td><td class="r sm">{{ doc.total_quantity | int }}</td></tr>
  </table>
  <hr>
  <table>
    <tr><td colspan="3" class="sec">Counted at close</td></tr>
    {%- for r in rows %}
    <tr><td style="width:40%">{{ r.mode_of_payment }}</td>
        <td class="r" style="width:32%">{{ money(r.closing_amount) }}</td>
        <td class="r" style="width:28%">{% if (r.difference | float) %}{{ money(r.difference) }}{% else %}&mdash;{% endif %}</td></tr>
    {%- endfor %}
    <tr><td class="sm">Total counted</td><td class="r sm">{{ money(ns.counted_total) }}</td>
        <td class="r sm">{% if ns.diff_total %}{{ money(ns.diff_total) }}{% else %}&mdash;{% endif %}</td></tr>
  </table>
  {%- set unpaid = doc.get("rm_unpaid_at_close") | float -%}
  {%- set unpaid_n = doc.get("rm_unpaid_checks") | int -%}
  <hr>
  <table>
    <tr><td colspan="2" class="sec">Not yet paid</td></tr>
    {%- if unpaid_n %}
    {%- for line in (doc.get("rm_unpaid_list") or "").split("\\n") if line.strip() %}
    {%- set bits = line.split("|") %}
    <tr><td class="lbl sm">{{ bits[0] | trim }}{% if bits | length > 1 %} &middot; {{ bits[1] | trim }}{% endif %}</td>
        <td class="r sm">{{ bits[2] | trim if bits | length > 2 else "" }}</td></tr>
    {%- endfor %}
    <tr class="big"><td class="lbl">{{ unpaid_n }} check(s)</td><td class="r">{{ money(unpaid) }}</td></tr>
    {%- else %}
    <tr><td colspan="2" class="sm">Nothing left on a table.</td></tr>
    {%- endif %}
  </table>
  <hr>
  <table>
    <tr class="big"><td class="lbl">CLOSED AT</td><td class="r">{{ money(doc.grand_total) }}</td></tr>
  </table>
  <div class="ft">{{ frappe.utils.format_datetime(frappe.utils.now(), "dd/MM/yyyy HH:mm") }}</div>
  <div class="tail"></div>
</div>
"""


def _ensure_day_report_format():
	"""The slip the cashier tears off at close: what the till opened with, what each
	tender took, what was counted, and what is still owed on tables."""
	name = "Etham Day Report"
	if frappe.db.exists("Print Format", name):
		# compare the template itself, never a hand-bumped marker: a marker that is
		# forgotten leaves the stored record frozen on an older build for good
		if (frappe.db.get_value("Print Format", name, "html") or "").strip() != _DAY_REPORT_HTML.strip():
			frappe.db.set_value("Print Format", name, {
				"html": _DAY_REPORT_HTML, "custom_format": 1, "font_size": 9,
				"pdf_generator": "wkhtmltopdf", "disabled": 0}, update_modified=False)
		return name
	frappe.get_doc({
		"doctype": "Print Format", "name": name, "doc_type": "POS Closing Entry",
		"module": "Accounts", "print_format_type": "Jinja", "standard": "No",
		"pdf_generator": "wkhtmltopdf", "disabled": 0, "font_size": 9, "custom_format": 1,
		"html": _DAY_REPORT_HTML,
	}).insert(ignore_permissions=True)
	return name


SHIPPED_PRINT_FORMATS = (
	("Etham Month Report", "POS Closing Entry", "etham_month_report.html"),
	("Etham Sales Report", "Etham Sales Report", "etham_sales_report.html"),
)
SHIPPED_PRINT_FORMAT_PROPS = {
	"print_format_type": "Jinja", "standard": "No", "custom_format": 1, "disabled": 0,
	"module": "Restaurant Management", "pdf_generator": "wkhtmltopdf", "font_size": 14,
	"margin_top": 15, "margin_bottom": 15, "margin_left": 15, "margin_right": 15, "page_number": "Hide",
}


def _shipped_asset(filename):
	with open(frappe.get_app_path("restaurant_management", "rm_shipped", filename)) as f:
		return f.read()


def _content_hash(text):
	return hashlib.sha1((text or "").encode("utf-8")).hexdigest()


def _ensure_sales_report_doctype():
	if frappe.db.exists("DocType", "Etham Sales Report"):
		return
	definition = frappe.parse_json(_shipped_asset("etham_sales_report.doctype.json"))
	default_format = definition.pop("default_print_format", None)
	frappe.get_doc(definition).insert(ignore_permissions=True)
	if default_format:
		frappe.db.set_value("DocType", "Etham Sales Report", "default_print_format", default_format,
		                    update_modified=False)
		frappe.clear_cache(doctype="Etham Sales Report")


def ensure_shipped_print_formats():
	edited_on_live = []
	for name, doc_type, filename in SHIPPED_PRINT_FORMATS:
		html = _shipped_asset(filename)
		shipped_key = "rm_shipped_print_format::" + name
		live = frappe.db.get_value("Print Format", name, "html")
		if live is None:
			frappe.get_doc(dict(SHIPPED_PRINT_FORMAT_PROPS, doctype="Print Format", name=name,
			                    doc_type=doc_type, html=html)).insert(ignore_permissions=True)
		elif _content_hash(live) != _content_hash(html):
			if _content_hash(live) != frappe.db.get_default(shipped_key):
				edited_on_live.append(name)
				continue
			frappe.db.set_value("Print Format", name, "html", html, update_modified=False)
		frappe.db.set_default(shipped_key, _content_hash(html))
	if edited_on_live:
		print("ENSURE drift: edited on live, not overwritten - pull into restaurant/patches/shipped/: "
		      + ", ".join(edited_on_live))
	return edited_on_live

# rm_status_labels: labels the floor reads, corrected in place. Only an exact
# match is touched, so a label someone has deliberately reworded is left alone.
_RM_STATUS_LABELS = {
	# ("Status Order PC", field): (what it says wrongly, what it should say)
	("Sent", "message"): ("Whiting", "Waiting"),
}


def _ensure_status_labels():
	"""The kitchen board's pill for a fired ticket said "Whiting"."""
	fixed = []
	for (name, field), (wrong, right) in _RM_STATUS_LABELS.items():
		if not frappe.db.exists("Status Order PC", name):
			continue
		if (frappe.db.get_value("Status Order PC", name, field) or "") == wrong:
			frappe.db.set_value("Status Order PC", name, field, right, update_modified=False)
			fixed.append("%s.%s" % (name, field))
	return fixed


def _ensure_order_account_template():
	"""rm_order_account_sync: put the 80mm template from the app FILE onto the
	Order Account record.

	Order Account is a STANDARD print format, so its html lives inside its .json
	and `get_print` renders from the DATABASE row. frappe's importer skips a
	standard doc whose file timestamp matches the row it already holds, so a
	bake can ship a new template that `bench migrate` and `reload-doc` both
	decline to import — and the bill, which is copied from this record, stays a
	build behind with nothing to show for it. That happened. Copy it outright."""
	import json, os
	path = os.path.join(frappe.get_app_path("restaurant_management"),
						"restaurant_management", "print_format", "order_account",
						"order_account.json")
	try:
		html = (json.load(open(path)).get("html") or "")
	except Exception:
		return None
	if not html:
		return None
	if (frappe.db.get_value("Print Format", "Order Account", "html") or "") != html:
		frappe.db.set_value("Print Format", "Order Account", {
			"html": html, "font_size": 9, "margin_top": 0, "margin_bottom": 0,
			"margin_left": 0, "margin_right": 0}, update_modified=False)
	return "Order Account"


def _ensure_till_withdrawal_accounts():
	"""rm_till_withdrawals: give each purpose an account the first time, never again.

	Only an EMPTY setting is filled, so an account the accountant has chosen is
	never overwritten by a deploy. Owner withdrawals go to an equity "Owner's
	Drawings" account (made under the company's Equity root if missing);
	Safaricom's charges to Bank Charges. Bank settlements go to the company's one
	bank ledger that is not a till's, or a new "Bank" ledger when it has none; with
	several the setting stays blank for the accountant, which hides that option."""
	settings = "Restaurant Settings"
	company = (frappe.defaults.get_global_default("company")
			   or frappe.db.get_value("Company", {}, "name"))
	if not company:
		return
	abbr = frappe.get_cached_value("Company", company, "abbr")
	if not frappe.db.get_value(settings, settings, "rm_tw_drawings_account"):
		name = frappe.db.get_value("Account", {"company": company, "account_name": "Owner's Drawings"}, "name")
		equity = frappe.db.get_value("Account", {"company": company, "root_type": "Equity", "is_group": 1,
												 "parent_account": ["is", "not set"]}, "name")
		if not name and equity:
			name = frappe.get_doc({"doctype": "Account", "account_name": "Owner's Drawings", "company": company,
								   "parent_account": equity, "root_type": "Equity", "account_type": "Equity",
								   "is_group": 0}).insert(ignore_permissions=True).name
		if name:
			frappe.db.set_single_value(settings, "rm_tw_drawings_account", name)
	if not frappe.db.get_value(settings, settings, "rm_tw_charges_account"):
		charges = frappe.db.exists("Account", "Bank Charges - %s" % abbr)
		if charges:
			frappe.db.set_single_value(settings, "rm_tw_charges_account", charges)
	if not frappe.db.get_value(settings, settings, "rm_tw_bank_account"):
		tills = frappe.get_all("Mode of Payment Account", filters={"company": company}, pluck="default_account")
		banks = frappe.get_all("Account", pluck="name", filters={
			"company": company, "account_type": "Bank", "is_group": 0, "disabled": 0, "name": ["not in", tills or [""]]})
		group = frappe.db.get_value("Account", {"company": company, "account_type": "Bank", "is_group": 1}, "name")
		if not banks and group:
			banks = [frappe.get_doc({"doctype": "Account", "account_name": "Bank", "company": company,
									 "parent_account": group, "account_type": "Bank",
									 "is_group": 0}).insert(ignore_permissions=True).name]
		if len(banks) == 1:
			frappe.db.set_single_value(settings, "rm_tw_bank_account", banks[0])


def _ensure_default_print_formats():
	"""rm_default_print_formats: name the 80mm format on the doctype itself.

	The desk's Print screen falls back to "Standard" when a doctype names no
	default - the full form dump, with no @page rule, which Chrome renders at
	Letter height. On an 80mm roll that is 279mm of paper per press, and it is
	how the day report came out as a field-by-field form instead of a slip."""
	# The closing slip is the owner's daily report wherever it exists: Etham
	# Z-Report (group and item sales, per-waiter sales and commission, cash
	# check), live since 29 Sep 2026. The day report is the fallback on a site
	# that has not got it.
	for dt, fmts in (("POS Closing Entry", ("Etham Z-Report", "Etham Day Report")),
					 ("POS Invoice", ("Etham Receipt",)),
					 ("Table Order", ("Etham Order Bill",))):
		fmt = next((f for f in fmts if frappe.db.exists("Print Format", f)), None)
		if not fmt:
			continue
		existing = frappe.db.get_value("Property Setter",
									   {"doc_type": dt, "property": "default_print_format"}, "name")
		if existing:
			if frappe.db.get_value("Property Setter", existing, "value") != fmt:
				frappe.db.set_value("Property Setter", existing, "value", fmt)
			continue
		frappe.get_doc({"doctype": "Property Setter", "doctype_or_field": "DocType",
						"doc_type": dt, "property": "default_print_format",
						"property_type": "Data", "value": fmt}).insert(ignore_permissions=True)


def _ensure_bill_format():
	"""The waiter's bill, branded and without the browser's URL across the top."""
	name = "Etham Order Bill"
	base = frappe.db.get_value("Print Format", "Order Account", "html")
	if not base:
		return None

	style = _THERMAL_CSS
	if frappe.db.exists("Print Format", name):
		current = frappe.db.get_value("Print Format", name, "html") or ""
		if "80mm auto" not in current:
			body = current.split("</style>", 1)[-1] if "<style>" in current else (base or current)
			frappe.db.set_value("Print Format", name, "html", _THERMAL_CSS + body,
								update_modified=False)
		frappe.db.set_value("Print Format", name, {"custom_format": 1,
							"pdf_generator": "wkhtmltopdf", "disabled": 0}, update_modified=False)
		return name

	frappe.get_doc({
		"doctype": "Print Format", "name": name, "doc_type": "Table Order",
		"module": "Restaurant Management", "print_format_type": "Jinja", "standard": "No",
		"pdf_generator": "wkhtmltopdf", "disabled": 0, "font_size": 12, "custom_format": 1,
		"html": style + base,
	}).insert(ignore_permissions=True)
	return name


def ensure_custom_fields():
	"""Idempotent: hangs the waiter link on the table, its orders and its invoices."""
	# rm_lang_fallback: frappe's get_locale_value() reads an unbound name when the
	# session has no language — any console before the setup wizard. Inserting a
	# print format validates its jinja and lands there, so a fresh deploy died at
	# the receipt format and never made the delivery room or the later fields.
	if not getattr(frappe.local, "lang", None):
		frappe.local.lang = "en"
	# and sweeps the menu: a dish left as a stock item cannot be sold at the till
	try:
		menu_sells_without_stock()
	except Exception:
		pass
	try:
		_ensure_readable_merge_log_names()
	except Exception:
		pass
	try:
		from restaurant_management.inventory import ensure_kitchen_stock  # rm_kitchen_stock
		ensure_kitchen_stock()
	except Exception:
		frappe.log_error(title="kitchen stock setup")
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
	from restaurant_management.whatsapp import NUMBERS_FIELD as WHATSAPP_NUMBERS_FIELD
	from restaurant_management.whatsapp import SETTINGS_FIELDS as WHATSAPP_SETTINGS_FIELDS

	# rm_kot_rounds: has the switch ever existed before this deploy? Captured
	# BEFORE the field is created, because the answer stops being knowable after.
	_kot_switch_existed = bool(frappe.db.exists(
		"Custom Field", {"dt": "Restaurant Object", "fieldname": "kot_rounds"}))

	create_custom_fields({
		"Restaurant Object": [dict(WAITER_FIELD, insert_after="current_user"),
							  dict(KOT_ROUNDS_FIELD, insert_after="group_items_by_order")],  # rm_kot_rounds
		"Table Order": [
			dict(WAITER_FIELD, insert_after="customer"),
			dict(BOOKING_FIELD, insert_after="waiter"),
		],
		"POS Invoice": [
			dict(WAITER_FIELD, insert_after="customer", read_only=1),
			dict(BOOKING_FIELD, insert_after="waiter"),
			dict(PAID_BY_FIELD, insert_after="customer"),
		],
		"Sales Invoice": [dict(PAID_BY_FIELD, insert_after="customer")],
		"POS Closing Entry": [dict(UNPAID_FIELD, insert_after="grand_total"),
							  dict(UNPAID_N_FIELD, insert_after="rm_unpaid_at_close"),
							  dict(UNPAID_LIST_FIELD, insert_after="rm_unpaid_checks")],
		"Restaurant Booking": [
			dict(WAITER_FIELD, insert_after="table"),
			dict(SEATED_FIELD, insert_after="reservation_end_time"),
			dict(LEFT_FIELD, insert_after="seated_at"),
		],
		"Restaurant Settings": [dict(DELIVERY_ROOM_FIELD, insert_after="multiple_pending_order"),
								dict(RECHECK_FIELD, insert_after="delivery_room"),
								dict(UNSENT_AT_PAYMENT_FIELD, insert_after="waiter_recheck_seconds"),  # rm_unsent_at_payment
								dict(BILL_TILL_FIELD, insert_after="rm_unsent_at_payment"),  # rm_bill_payment
								dict(BILL_PAYMENT_FIELD, insert_after="rm_bill_till_number"),  # rm_bill_payment
								dict(COMMISSION_FIELD, insert_after="rm_bill_payment_details"),
								dict(KITCHEN_PRINT_FIELD, insert_after="rm_waiter_commission_pct"),
								dict(TW_SECTION, insert_after="rm_print_kitchen_on_send"),  # rm_till_withdrawals
								dict(TW_DRAWINGS_FIELD, insert_after="rm_tw_section"),
								dict(TW_BANK_FIELD, insert_after="rm_tw_drawings_account"),
								dict(TW_CHARGES_FIELD, insert_after="rm_tw_bank_account"),
								*WHATSAPP_SETTINGS_FIELDS],
		"Notification": [WHATSAPP_NUMBERS_FIELD],
		"POS Closing Entry Detail": [dict(WITHDRAWN_FIELD, insert_after="expected_amount")],  # rm_till_withdrawals
		"Order Entry Item": [dict(WAITER_FIELD, insert_after="item_name", read_only=1),
							  dict(KOT_ROUND_FIELD, insert_after="ordered_time")],  # rm_kot_rounds
	}, ignore_validate=True)

	# rm_kot_rounds: create_custom_fields' default only reaches rows made after
	# it, so the centres that already exist would come up with the switch off and
	# nobody would know why nothing changed.
	#
	# ONE-SHOT, and that is the whole point. This runs on EVERY deploy. If a
	# manager unticks "A ticket per fired round" to get the board back to one card
	# per check mid-service, the next deploy — very possibly the one carrying the
	# fix for whatever made them untick it — must not silently turn it back on.
	# The switch is the documented rollback; a rollback that cannot outlive a
	# deploy is not a rollback.
	if not _kot_switch_existed:
		try:
			for pc in frappe.get_all("Restaurant Object", filters={"type": "Production Center"},
									 pluck="name"):
				if frappe.db.get_value("Restaurant Object", pc, "kot_rounds") in (None, 0, "0"):
					frappe.db.set_value("Restaurant Object", pc, "kot_rounds", 1,
										update_modified=False)
		except Exception:
			frappe.log_error(title="kot_rounds default")

	# The pad's client flow reads these before an item can land; without them a
	from frappe.permissions import add_permission
	for dt in ("Item", "Item Price", "Item Group", "UOM", "POS Profile", "POS Settings",
			   "Stock Settings", "Selling Settings", "Accounts Settings", "Company",
			   "Price List", "Restaurant Settings", "Restaurant Menu", "Mode of Payment",
			   "Sales Taxes and Charges Template", "Account", "Cost Center", "Warehouse",
			   "Customer", "Customer Group", "Territory"):
		try:
			add_permission(dt, "Restaurant User", 0)
		except Exception:
			pass

	# Card is a real tender at the counter.
	for profile in frappe.get_all("POS Profile", fields=["name", "company"]):
		have = {r.mode_of_payment for r in frappe.get_all(
			"POS Payment Method", filters={"parent": profile.name}, fields=["mode_of_payment"])}
		for mode in sorted(have | {"Cash", "M-Pesa", "Credit Card"}):
			if not frappe.db.exists("Mode of Payment", mode):
				continue
			if not _ensure_mode_account(mode, profile.company) or mode in have:
				continue
			doc = frappe.get_doc("POS Profile", profile.name)
			doc.append("payments", {"mode_of_payment": mode, "default": 0})
			doc.flags.ignore_permissions = True
			try:
				doc.save()
			except Exception:
				# a tender the books cannot post to must never reach the till
				frappe.log_error(title="pos profile payment mode")
				frappe.db.rollback()

	# Categories already made under erpnext's Asset Category carry over, so the two
	# they set up by hand are not lost to a doctype that no longer demands accounts.
	if frappe.db.exists("DocType", "Restaurant Asset Category"):
		for cat in frappe.get_all("Asset Category", pluck="name"):
			if not frappe.db.exists("Restaurant Asset Category", cat):
				frappe.get_doc({"doctype": "Restaurant Asset Category",
								"category_name": cat}).insert(ignore_permissions=True)

	# One table, one ticket: without this the kitchen gets a separate card per dish,
	# so a party of three reads as three unrelated orders on the board.
	for centre in frappe.get_all("Restaurant Object", filters={"type": "Production Center"},
								 pluck="name"):
		frappe.db.set_value("Restaurant Object", centre, "group_items_by_order", 1,
							update_modified=False)

	# Two parties on one table means two open checks on it.
	frappe.db.set_single_value("Restaurant Settings", "multiple_pending_order", 1)

	# an earlier bake created these visible; a form then demanded them
	for dt in ("Table Order", "POS Invoice"):
		cf = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": "booking"}, "name")
		if cf:
			frappe.db.set_value("Custom Field", cf, {"hidden": 1, "reqd": 0}, update_modified=False)

	receipt = _ensure_receipt_format()
	_ensure_status_labels()  # rm_status_labels
	_ensure_order_account_template()  # rm_order_account_sync
	_ensure_bill_format()
	_ensure_day_report_format()
	_ensure_sales_report_doctype()
	ensure_shipped_print_formats()
	_ensure_default_print_formats()
	try:
		_ensure_till_withdrawal_accounts()  # rm_till_withdrawals
	except Exception:
		frappe.log_error(title="till withdrawal accounts")
	try:
		_ensure_delivery()
	except Exception:
		# setup sugar must never block a deploy; the trace goes to Error Log
		frappe.log_error(title="ensure delivery setup")
	for p in frappe.get_all("POS Profile", pluck="name"):
		if not frappe.db.get_value("POS Profile", p, "print_format"):
			frappe.db.set_value("POS Profile", p, "print_format", receipt, update_modified=False)

	for role in ("Kitchen Station", "Waiter Station"):
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)

	_ensure_procurement()

	# frappe 417s a PDF whose print format never chose a generator.
	for pf in frappe.get_all("Print Format", filters={"pdf_generator": ["is", "not set"]}, pluck="name"):
		frappe.db.set_value("Print Format", pf, "pdf_generator", "wkhtmltopdf", update_modified=False)
	frappe.db.commit()
	return "ok"


def _ensure_mode_account(mode, company):
	"""A mode with no account for the company makes the whole POS Profile invalid, and an
	invalid profile stops the order pad opening at all."""
	if frappe.db.exists("Mode of Payment Account", {"parent": mode, "company": company}):
		return True
	account = (frappe.db.get_value("Mode of Payment Account",
								   {"parent": "M-Pesa", "company": company}, "default_account")
			   or frappe.db.get_value("Company", company, "default_bank_account")
			   or frappe.db.get_value("Company", company, "default_cash_account"))
	if not account:
		return False
	doc = frappe.get_doc("Mode of Payment", mode)
	doc.append("accounts", {"company": company, "default_account": account})
	doc.flags.ignore_permissions = True
	doc.save()
	return True


def payment_summary(doc):
	"""Cash 120, M-Pesa 700/UIADV63661 — every mode on the bill, in one readable line."""
	parts = []
	for row in doc.get("payments") or []:
		if not row.mode_of_payment or not frappe.utils.flt(row.amount):
			continue
		amount = frappe.utils.fmt_money(row.amount, currency=doc.get("currency"))
		ref = (row.get("reference_no") or "").strip()
		parts.append("%s %s%s" % (row.mode_of_payment, amount, ("/" + ref) if ref else ""))
	return ", ".join(parts)


def stamp_payment_modes(doc, method=None):
	"""Never fatal: a bill must submit even if this display field cannot be written."""
	try:
		if not frappe.db.has_column(doc.doctype, "rm_paid_by"):
			return
		frappe.db.set_value(doc.doctype, doc.name, "rm_paid_by", payment_summary(doc),
							update_modified=False)
	except Exception:
		frappe.log_error(title="stamp payment modes")


def _initials(name):
	parts = [p for p in (name or "").split() if p]
	if len(parts) > 1:
		return (parts[0][0] + parts[-1][0]).upper()
	return (parts[0][:2].upper() if parts else "?")


@frappe.whitelist()
def waiters():
	"""The active waiters, for the terminal's name pad. Never returns PINs."""
	rows = frappe.get_all(
		"Restaurant Waiter",
		filters={"active": 1},
		fields=["name", "waiter_name", "colour"],
		order_by="waiter_name",
	)
	for r in rows:
		r["initials"] = _initials(r["waiter_name"])
	return rows


def _verify_pin(waiter, pin):
	import hmac

	from frappe.utils.password import get_decrypted_password

	row = frappe.db.get_value("Restaurant Waiter", waiter, ["name", "waiter_name", "active"], as_dict=True)
	if not row:
		frappe.throw(frappe._("Unknown waiter"))
	if not row.active:
		frappe.throw(frappe._("{0} is not on the active list").format(row.waiter_name))

	stored = get_decrypted_password("Restaurant Waiter", waiter, "pin", raise_exception=False)
	if not stored or not hmac.compare_digest(str(pin).strip(), str(stored)):
		frappe.throw(frappe._("Wrong PIN"))
	return row


def _token_key(waiter):
	return "rm_waiter_token:{0}:{1}".format(frappe.session.user, waiter)


def _authorised(waiter, pin=None, token=None):
	# A PIN is tapped once per shift on the terminal; the token stands in for it
	if pin:
		return _verify_pin(waiter, pin)
	if token and frappe.cache().get_value(_token_key(waiter)) == token:
		return frappe.db.get_value("Restaurant Waiter", waiter, ["name", "waiter_name", "active"], as_dict=True)
	frappe.throw(frappe._("Tap your PIN to sign in first"))


@frappe.whitelist()
def waiter_sign_in(waiter, pin):
	"""Sign a waiter on to this terminal for the shift."""
	row = _verify_pin(waiter, pin)
	token = frappe.generate_hash(length=32)
	frappe.cache().set_value(_token_key(waiter), token, expires_in_sec=12 * 60 * 60)
	return {
		"waiter": row.name,
		"waiter_name": row.waiter_name,
		"initials": _initials(row.waiter_name),
		"token": token,
		"checkin": _log_checkin(row.name, "IN"),
	}


@frappe.whitelist()
def claim_table(table, waiter, pin=None, token=None):
	"""Give a table to a waiter — Toast's 'change server', one owner per table."""
	row = _authorised(waiter, pin, token)

	if not frappe.db.exists("Restaurant Object", table):
		frappe.throw(frappe._("Unknown table"))
	if not house_shift():
		frappe.throw(frappe._("The counter is closed. Open the day before claiming tables."))

	frappe.db.set_value("Restaurant Object", table, "waiter", waiter)
	for order in frappe.get_all(
		"Table Order", filters={"table": table, "status": ["not in", ["Cancelled", "Invoiced"]]}
	):
		frappe.db.set_value("Table Order", order.name, "waiter", waiter)
	frappe.db.commit()

	return {"waiter": waiter, "waiter_name": row.waiter_name, "initials": _initials(row.waiter_name)}


@frappe.whitelist()
def floor_waiters():
	"""Which waiter holds which table, for the floor's badges."""
	rows = frappe.get_all("Restaurant Object", filters={"type": "Table"}, fields=["name", "waiter"])
	colours = {w.name: w.colour for w in frappe.get_all("Restaurant Waiter", fields=["name", "colour"])}
	return {
		r.name: {"waiter": r.waiter, "initials": _initials(r.waiter), "colour": colours.get(r.waiter) or "#4b5563"}
		for r in rows if r.waiter
	}


# ---- the door: waitlist and reservations -----------------------------------

def _company():
    # A site with no global default still has a Company; the old bare-name
    return (frappe.defaults.get_global_default("company")
            or frappe.db.get_value("Company", {}, "name"))


def _waited_minutes(since):
    if not since:
        return 0
    return int((frappe.utils.now_datetime() - frappe.utils.get_datetime(since)).total_seconds() // 60)


def _booking_row(b):
    return {
        "name": b.name,
        "guest": frappe.db.get_value("Customer", b.customer, "customer_name") or b.customer or "Guest",
        "covers": b.no_of_people or 0,
        "contact": b.contact_number or "",
        "status": b.status,
        "table": b.table,
        "table_label": frappe.db.get_value("Restaurant Object", b.table, "description") if b.table else "",
        "at": str(b.reservation_time or ""),
        "waited": _waited_minutes(b.creation),
    }


@frappe.whitelist()
def waitlist():
    """Parties waiting at the door, longest wait first."""
    rows = frappe.get_all(
        "Restaurant Booking",
        filters={"status": "Waitlisted"},
        fields=["name", "customer", "no_of_people", "contact_number", "status", "table",
                "reservation_time", "creation"],
        order_by="creation asc",
    )
    return [_booking_row(frappe._dict(r)) for r in rows]


@frappe.whitelist()
def add_to_waitlist(guest_name, covers=2, contact=None):
    """Put a walk-in on the queue without holding a table."""
    guest_name = (guest_name or "").strip()
    if not guest_name:
        frappe.throw(frappe._("A guest name is required"))

    now = frappe.utils.now_datetime()
    booking = frappe.get_doc({
        "doctype": "Restaurant Booking",
        "customer": _walkin_customer(guest_name, contact),
        "contact_number": contact,
        "no_of_people": int(covers or 1),
        "reservation_time": now,
        "reservation_end_time": frappe.utils.add_to_date(now, hours=2),
        "status": "Waitlisted",
        "company": _company(),
    })
    booking.insert(ignore_permissions=True)
    frappe.db.commit()
    return _booking_row(booking)


@frappe.whitelist()
def book_table(guest_name, covers=2, when=None, contact=None, table=None):
    """Take a reservation for later. No table is held: it is chosen on arrival,
    which is how a floor actually works — the right table depends on the night."""
    guest_name = (guest_name or "").strip()
    if not guest_name:
        frappe.throw(frappe._("A guest name is required"))
    when = frappe.utils.get_datetime(when) if when else frappe.utils.now_datetime()
    if table:
        _seats_or_throw(table, covers)

    booking = frappe.get_doc({
        "doctype": "Restaurant Booking",
        "customer": _walkin_customer(guest_name, contact),
        "contact_number": contact,
        "no_of_people": int(covers or 2),
        "reservation_time": when,
        "reservation_end_time": frappe.utils.add_to_date(when, hours=2),
        "table": table,
        "status": "Open",
        "company": _company(),
    })
    booking.insert(ignore_permissions=True)
    frappe.db.commit()
    return _booking_row(booking)


@frappe.whitelist()
def seat_from_waitlist(booking, table, waiter=None):
    """Give a waiting party a table: the queue's whole purpose."""
    doc = frappe.get_doc("Restaurant Booking", booking)
    obj = frappe.db.get_value("Restaurant Object", table, ["name", "room", "company"], as_dict=True)
    if not obj:
        frappe.throw(frappe._("Unknown table"))
    if not house_shift():
        frappe.throw(frappe._("The counter is closed. Open the day before seating guests."))
    _seats_or_throw(obj.name, doc.no_of_people)

    now = frappe.utils.now_datetime()
    doc.table = obj.name
    doc.status = "Open"
    # reservation_time stays the time they arrived or were promised — overwriting it
    doc.seated_at = now
    doc.reservation_end_time = frappe.utils.add_to_date(now, hours=2)
    if waiter and frappe.db.has_column("Restaurant Booking", "waiter"):
        doc.waiter = waiter
    doc.save(ignore_permissions=True)

    frappe.db.set_value("Restaurant Object", obj.name, "customer", doc.customer)
    frappe.db.commit()

    return {"booking": doc.name, "table": obj.name, "room": obj.room,
            "order": _open_check(doc, obj), "waited": _waited_minutes(doc.creation)}


@frappe.whitelist()
def close_booking(booking, status="No Show"):
    """Mark a party as a no-show, or as having left before being seated."""
    if status not in ("No Show", "Cancelled"):
        frappe.throw(frappe._("Use No Show or Cancelled"))
    frappe.db.set_value("Restaurant Booking", booking, "status", status)
    frappe.db.commit()
    return {"booking": booking, "status": status}


@frappe.whitelist()
def reservations(day=None):
    """Bookings for a day, so the host can see who is expected."""
    day = day or frappe.utils.today()
    filters = {"reservation_time": ["between", [day + " 00:00:00", day + " 23:59:59"]],
               "status": ["!=", "Waitlisted"]}
    # A party already sitting down is on the floor, not at the door.
    if frappe.db.has_column("Restaurant Booking", "seated_at"):
        filters["seated_at"] = ["is", "not set"]
    rows = frappe.get_all(
        "Restaurant Booking",
        filters=filters,
        fields=["name", "customer", "no_of_people", "contact_number", "status", "table",
                "reservation_time", "creation"],
        order_by="reservation_time asc",
    )
    return [_booking_row(frappe._dict(r)) for r in rows]


@frappe.whitelist()
def door_summary():
    """One call for the door button's badge and the panel's header."""
    waiting = waitlist()
    turns = turn_metrics()
    return {
        "waiting": len(waiting),
        "covers_waiting": sum(w["covers"] for w in waiting),
        "longest_wait": max([w["waited"] for w in waiting], default=0),
        "free_tables": len(free_tables()),
        "expected_today": len(reservations()),
        # the host quotes a wait off the average turn, so it belongs on the door
        "avg_turn": turns["avg_turn"],
        "turns_today": turns["turns"],
        "seated_now": turns["seated_now"],
    }


@frappe.whitelist()
def free_table(table, status="Success", booking=None):
    """Close the party whose check was paid, giving its seats back.

    On a shared table only that party leaves; closing every booking would evict
    the strangers sitting next to them.
    """
    now = frappe.utils.now_datetime()
    closed = []
    filters = {"table": table, "status": "Open"}
    if booking:
        filters = {"name": booking, "status": "Open"}
    for b in frappe.get_all("Restaurant Booking", filters=filters, fields=["name"]):
        frappe.db.set_value("Restaurant Booking", b.name,
                            {"status": status, "left_at": now}, update_modified=False)
        closed.append(b.name)
    # Nobody left sitting clears the tile — even when this call closed no booking:
    if not parties_at(table):
        frappe.db.set_value("Restaurant Object", table,
                            {"customer": None, "current_user": None}, update_modified=False)
    # set_value publishes nothing: every open floor kept the seated tile until
    try:
        frappe.get_doc("Restaurant Object", table)._on_update()
    except Exception:
        pass
    # after the commit: a floor that refetches on this event must read the freed table
    frappe.publish_realtime("rm_table_freed", {"table": table}, after_commit=True)

    frappe.db.commit()
    return {"table": table, "closed": closed}


def _turn_rows(from_date=None, to_date=None):
    """One row per table: parties served, covers, and how long they sat."""
    from_date = from_date or frappe.utils.today()
    to_date = to_date or from_date
    # The stamps are custom fields; without them there are no turns to report,
    if not frappe.db.has_column("Restaurant Booking", "seated_at"):
        return []

    bookings = frappe.db.sql(
        """
        select b.table as tbl, b.no_of_people as covers,
            coalesce(b.seated_at, b.reservation_time) as seated, b.left_at as left_at
        from `tabRestaurant Booking` b
        where b.left_at is not null
            and b.status = 'Success'
            and b.table is not null and b.table != ''
            and date(b.left_at) between %(from_date)s and %(to_date)s
        """,
        {"from_date": from_date, "to_date": to_date},
        as_dict=True,
    )

    tables = {t.name: t for t in frappe.get_all(
        "Restaurant Object", filters={"type": "Table"},
        fields=["name", "description", "room", "no_of_seats"])}

    by_table = {}
    for b in bookings:
        if not b.seated or not b.left_at:
            continue
        minutes = int((frappe.utils.get_datetime(b.left_at)
                       - frappe.utils.get_datetime(b.seated)).total_seconds() // 60)
        # A clock that runs backwards, or a party parked overnight, is bad data
        if minutes < 0 or minutes > 12 * 60:
            continue
        row = by_table.setdefault(b.tbl, {"turns": 0, "covers": 0, "minutes": []})
        row["turns"] += 1
        row["covers"] += int(b.covers or 0)
        row["minutes"].append(minutes)

    out = []
    for name, agg in by_table.items():
        t = tables.get(name) or frappe._dict()
        seats = t.get("no_of_seats") or 0
        mins = agg["minutes"]
        out.append({
            "table": name,
            "table_label": t.get("description") or name,
            "room": t.get("room") or "",
            "seats": seats,
            "turns": agg["turns"],
            "covers": agg["covers"],
            "avg_turn": int(sum(mins) / len(mins)) if mins else 0,
            "longest_turn": max(mins) if mins else 0,
            "turns_per_seat": round(agg["turns"] / seats, 2) if seats else 0,
        })
    out.sort(key=lambda r: (-r["turns"], r["table_label"]))
    return out


@frappe.whitelist()
def turn_metrics(day=None):
    """How the floor performed: turns, covers and average sitting time."""
    rows = _turn_rows(day, day)
    all_minutes = [r["avg_turn"] for r in rows for _ in range(r["turns"])]
    turns = sum(r["turns"] for r in rows)
    seated_now = frappe.db.count("Restaurant Booking", {"status": "Open", "table": ["!=", ""]})
    total_tables = frappe.db.count("Restaurant Object", {"type": "Table"})
    return {
        "day": day or frappe.utils.today(),
        "turns": turns,
        "covers": sum(r["covers"] for r in rows),
        "avg_turn": int(sum(all_minutes) / len(all_minutes)) if all_minutes else 0,
        "longest_turn": max([r["longest_turn"] for r in rows], default=0),
        "tables_used": len(rows),
        "total_tables": total_tables,
        "seated_now": seated_now,
        "turns_per_table": round(turns / total_tables, 2) if total_tables else 0,
        "tables": rows,
    }


# ---- staff: the floor's PIN pad doubles as the shift clock ------------------


def _has_hrms():
    return "hrms" in frappe.get_installed_apps()


def _last_log(employee):
    rows = frappe.get_all(
        "Employee Checkin",
        filters={"employee": employee, "time": [">=", frappe.utils.today() + " 00:00:00"]},
        fields=["name", "log_type", "time"],
        # Employee Checkin.time keeps only seconds, so two logs can tie —
        order_by="time desc, creation desc",
        limit=1,
    )
    return rows[0] if rows else None


def _log_checkin(waiter, log_type):
    """Record a floor sign-in as attendance. Never fatal: a waiter must be able
    to start serving even if HR bookkeeping fails."""
    if not _has_hrms():
        return None
    employee = frappe.db.get_value("Restaurant Waiter", waiter, "employee")
    if not employee:
        return None
    try:
        last = _last_log(employee)
        if last and last["log_type"] == log_type:
            return last["name"]
        doc = frappe.get_doc({
            "doctype": "Employee Checkin",
            "employee": employee,
            "log_type": log_type,
            "time": frappe.utils.now_datetime(),
            "device_id": "POS",
        })
        doc.insert(ignore_permissions=True)
        frappe.db.commit()
        return doc.name
    except Exception:
        frappe.log_error(title="waiter checkin")
        return None


@frappe.whitelist()
def waiter_sign_out(waiter, pin=None, token=None):
    """Sign a waiter off the terminal and close their attendance for the shift."""
    row = _authorised(waiter, pin, token)
    frappe.cache().delete_value(_token_key(waiter))
    return {"waiter": row.name, "waiter_name": row.waiter_name,
            "checkin": _log_checkin(waiter, "OUT")}


@frappe.whitelist()
def staff():
    """The roster a manager needs: who is on, who they are in HR, tables held."""
    held = {}
    for r in frappe.get_all("Restaurant Object", filters={"type": "Table"}, fields=["name", "waiter"]):
        if r.waiter:
            held[r.waiter] = held.get(r.waiter, 0) + 1

    out = []
    for w in frappe.get_all(
        "Restaurant Waiter",
        fields=["name", "waiter_name", "active", "colour", "employee", "user"],
        order_by="waiter_name",
    ):
        row = {
            "waiter": w.name,
            "waiter_name": w.waiter_name,
            "initials": _initials(w.waiter_name),
            "active": bool(w.active),
            "colour": w.colour,
            "employee": w.employee,
            "user": w.user,
            "tables": held.get(w.name, 0),
            "designation": "",
            "on_shift": False,
            "since": "",
        }
        if w.employee:
            row["designation"] = frappe.db.get_value("Employee", w.employee, "designation") or ""
            if _has_hrms():
                last = _last_log(w.employee)
                row["on_shift"] = bool(last and last["log_type"] == "IN")
                row["since"] = str(last["time"]) if last else ""
        out.append(row)
    return out


@frappe.whitelist()
def link_employee(waiter, employee):
    """Point a waiter at their HR record so the PIN pad can clock them in."""
    if not frappe.db.exists("Employee", employee):
        frappe.throw(frappe._("Unknown employee"))
    frappe.db.set_value("Restaurant Waiter", waiter, "employee", employee)
    frappe.db.commit()
    return {"waiter": waiter, "employee": employee}


# ---- deleting a table ------------------------------------------------------

OPEN_ORDER_STATES = ["not in", ["Invoiced", "Cancelled"]]


# rm_table_delete: this used to count only *invoiced* checks, while frappe refuses
# a delete over ANY linked row — a cancelled check, a released seating — so it
# called such a table deletable and the trash then threw the raw link error.
# "Close them and delete it?" could never work for the same reason: releasing
# cancels the checks and seatings but keeps them on record. Both now ask frappe's
# own link check (_floor_links, shared with deleting a room).
@frappe.whitelist()
def table_blockers(table):
    """What is stopping this table from being deleted, in plain terms."""
    obj = frappe.db.get_value("Restaurant Object", table, ["name", "description"], as_dict=True)
    if not obj:
        frappe.throw(frappe._("That table no longer exists"))
    if not frappe.has_permission("Restaurant Object", "delete"):
        frappe.throw(frappe._("Deleting a table is a manager's job."), frappe.PermissionError)

    open_orders = frappe.get_all(
        "Table Order", filters={"table": table, "status": OPEN_ORDER_STATES},
        fields=["name", "status", "amount"], order_by="creation")
    invoiced = frappe.get_all(
        "Table Order", filters={"table": table, "status": "Invoiced"}, fields=["name"])
    bookings = frappe.get_all(
        "Restaurant Booking", filters={"table": table, "status": "Open"}, fields=["name"])
    label = obj.description or table
    held = _floor_links([table]).get(table, {})

    return {
        "table": table,
        "label": label,
        "open_orders": open_orders,
        "invoiced_orders": len(invoiced),
        "open_bookings": len(bookings),
        "reasons": [_describe_hold(label, held)] if held else [],
        # checks or seatings, as opposed to a screen restricted to it
        "on_record": bool({"Table Order", "Restaurant Booking"} & set(held)),
        "deletable": not held,
    }


@frappe.whitelist(methods=["POST"])
def delete_table(table):
    """Delete a table (or a screen) on the floor, or say plainly what keeps it."""
    b = table_blockers(table)
    if b["reasons"]:
        frappe.throw("<br>".join(frappe.utils.escape_html(r) for r in b["reasons"]),
                     title=frappe._("{0} can't be deleted").format(b["label"]))
    frappe.db.delete("Restaurant Permission", {"object_name": table})
    frappe.delete_doc("Restaurant Object", table)
    return {"table": table}


@frappe.whitelist()
def release_table(table):
    """Close the unpaid checks and seatings holding a table. Never touches an
    invoiced order — that is a sale, and the table is part of its record."""
    # Voiding checks hides sales, so it belongs to whoever can bank the day —
    if not frappe.has_permission("POS Closing Entry", ptype="create"):
        frappe.throw(frappe._("Releasing a table is the cashier's or manager's job."),
                     frappe.PermissionError)
    closed_orders, closed_bookings = [], []

    for o in frappe.get_all("Table Order", filters={"table": table, "status": OPEN_ORDER_STATES},
                            fields=["name", "docstatus"]):
        if o.docstatus == 1:
            frappe.get_doc("Table Order", o.name).cancel()
        # Cancelled, never deleted: show_in_pos takes it off the floor and the food
        frappe.db.set_value("Table Order", o.name, {"status": "Cancelled", "show_in_pos": 0},
                            update_modified=False)
        closed_orders.append(o.name)

    now = frappe.utils.now_datetime()
    for b in frappe.get_all("Restaurant Booking", filters={"table": table, "status": "Open"},
                            fields=["name"]):
        values = {"status": "Cancelled"}
        if frappe.db.has_column("Restaurant Booking", "left_at"):
            values["left_at"] = now
        frappe.db.set_value("Restaurant Booking", b.name, values, update_modified=False)
        closed_bookings.append(b.name)

    frappe.db.set_value("Restaurant Object", table,
                        {"customer": None, "current_user": None, "waiter": None},
                        update_modified=False)
    frappe.db.commit()

    # Tell every open floor the tile changed, or the old badge waits for a reload.
    try:
        frappe.get_doc("Restaurant Object", table)._on_update()
    except Exception:
        frappe.log_error(title="release_table synchronize")

    return {"table": table, "orders": closed_orders, "bookings": closed_bookings}


# ---- deleting a room -------------------------------------------------------
# rm_room_delete: upstream's Delete Room fetched `_delete` without calling it
# (api.call only invokes a method when args are sent), so nothing ever went.
# Called properly, frappe still refuses while ANY row links the room — its own
# tables first, then every check or seating ever made in it, cancelled ones too.
# So a room goes together with what stands in it, and only when nothing on
# record points at any of it: Table Order is never deleted, and a check whose
# table had vanished would be a dead link in the books.

# Child rows that only describe the floor, and go with it.
_ROOM_CASCADE_PARENTS = {"Restaurant Permission Manage"}


def _floor_links(names):
	"""Records outside `names` that link any of them: {name: {doctype: {docname}}}.

	Asks the same two questions frappe.delete_doc asks before it deletes."""
	from frappe.model.delete_doc import get_dynamic_linked_docs, get_linked_docs

	held = {}
	for name in names:
		doc = frappe.get_doc("Restaurant Object", name)
		for link in get_linked_docs(doc) + get_dynamic_linked_docs(doc):
			dt, dn = link["reference_doctype"], link["reference_docname"]
			if dt == "Restaurant Object" and dn in names:
				continue  # the room's own tables, or a screen in it restricted to them
			if dt in _ROOM_CASCADE_PARENTS:
				continue
			held.setdefault(name, {}).setdefault(dt, set()).add(dn)
	return held


def _describe_hold(label, by_doctype):
	_ = frappe._
	parts = []
	for dt in sorted(by_doctype):
		found = by_doctype[dt]
		if dt == "Table Order":
			parts.append(_("{0} check(s) on record").format(len(found)))
		elif dt == "Restaurant Booking":
			parts.append(_("{0} seating(s) or booking(s) on record").format(len(found)))
		elif dt == "Restaurant Settings":
			parts.append(_("it is the delivery room in Restaurant Settings"))
		elif dt == "Restaurant Object":
			parts.append(_("{0} only take(s) orders from it").format(", ".join(sorted(found))))
		else:
			parts.append(_("{0} {1} record(s) point at it").format(len(found), _(dt)))
	return "{0}: {1}".format(label, "; ".join(parts))


@frappe.whitelist()
def room_blockers(room):
	"""What deleting this room takes with it, and what stops it, in plain terms."""
	obj = frappe.db.get_value("Restaurant Object", room, ["name", "description", "type"], as_dict=True)
	if not obj or obj.type != "Room":
		frappe.throw(frappe._("That room no longer exists"))
	if not frappe.has_permission("Restaurant Object", "delete"):
		frappe.throw(frappe._("Deleting a room is a manager's job."), frappe.PermissionError)

	# Screens before tables: a production center restricted to a table in this
	# room links that table, so it has to go first.
	contents = frappe.get_all("Restaurant Object", filters={"room": room},
	                          fields=["name", "description", "type"], order_by="description asc")
	contents.sort(key=lambda o: o.type == "Table")
	label = {room: obj.description or room}
	label.update({o.name: o.description or o.name for o in contents})
	names = [room] + [o.name for o in contents]
	held = _floor_links(names)

	return {
		"room": room,
		"label": label[room],
		"contents": [{"name": o.name, "label": label[o.name], "type": o.type} for o in contents],
		"reasons": [_describe_hold(label[n], held[n]) for n in names if n in held],
		# checks or seatings, as opposed to a setting that can be changed
		"on_record": any({"Table Order", "Restaurant Booking"} & set(by_dt) for by_dt in held.values()),
	}


@frappe.whitelist(methods=["POST"])
def delete_room(room):
	"""Delete a room and everything standing in it — all of it, or none."""
	b = room_blockers(room)
	if b["reasons"]:
		frappe.throw("<br>".join(frappe.utils.escape_html(r) for r in b["reasons"]),
		             title=frappe._("{0} can't be deleted").format(b["label"]))

	contents = [o["name"] for o in b["contents"]]
	frappe.db.delete("Restaurant Permission", {"object_name": ("in", contents + [room])})
	for name in contents:
		frappe.delete_doc("Restaurant Object", name)
	frappe.delete_doc("Restaurant Object", room)
	return {"room": room, "deleted": contents}


# ---- closing the day -------------------------------------------------------


def _open_shift_doc(pos_profile=None):
    filters = {"status": "Open", "docstatus": 1}
    if pos_profile:
        filters["pos_profile"] = pos_profile
    name = frappe.db.get_value("POS Opening Entry", filters, "name", order_by="period_start_date desc")
    return frappe.get_doc("POS Opening Entry", name) if name else None


# rm_closing_once: one closing per shift. erpnext posts a closing's books in a
# background job, and when that job lost its race with the closing's own commit
# the shift stayed "Open" — so the next close (or the next morning's open) banked
# the same shift again and emailed the report again. A shift that already has a
# submitted closing is now finished, never banked twice.


def _shift_closing(shift_name):
    """The submitted closing that already banked this shift, if any."""
    return frappe.db.get_value("POS Closing Entry", {"pos_opening_entry": shift_name, "docstatus": 1},
                               "name", order_by="creation asc")


def _finish_closing(name):
    """Post the books of a closing that is still Queued or Failed, here and now.

    Runs erpnext's own merge in this request. Returns False while the background
    job still holds it, so the two never post the same invoices."""
    from erpnext.accounts.doctype.pos_invoice_merge_log.pos_invoice_merge_log import (
        create_merge_logs,
        get_invoice_customer_map,
    )
    from frappe.utils.background_jobs import is_job_enqueued

    if is_job_enqueued("pos_invoice_merge::" + name):
        return False
    status = frappe.db.get_value("POS Closing Entry", name, "status", for_update=True)
    if status in ("Queued", "Failed"):
        closing = frappe.get_doc("POS Closing Entry", name)
        create_merge_logs(get_invoice_customer_map(closing.get("pos_invoices")), closing)
    return True


def _close_banked(name, shift):
    """close_day/open_day for a shift that already has a closing: finish that one."""
    try:
        finished = _finish_closing(name)
    except Exception:
        frappe.log_error(title="close_day could not finish " + name)
        frappe.throw(frappe._("{0} already banked this day, but its books could not be posted. The reason"
                              " is in Error Log under 'close_day could not finish {0}'.").format(name))
    if not finished:
        frappe.throw(frappe._("{0} is still being posted. Try again in a minute.").format(name),
                     title=frappe._("Closing in progress"))
    closing = frappe.get_doc("POS Closing Entry", name)
    return {"closed": name, "shift": shift.name, "already": 1, "waiters_restored": [],
            "open_checks_detail": [], "invoices": len(closing.get("pos_invoices") or []),
            "sales": frappe.utils.flt(closing.grand_total), "open_checks_left": 0,
            "parties_closed": 0, "sections_cleared": 0,
            "variance": [{"mode_of_payment": r.mode_of_payment,
                          "expected": frappe.utils.flt(r.expected_amount),
                          "counted": frappe.utils.flt(r.closing_amount),
                          "difference": frappe.utils.flt(r.difference)}
                         for r in closing.get("payment_reconciliation") or []]}


def refuse_second_closing(doc, method=None):
    """POS Closing Entry before_submit: one closing per shift, from any screen.

    The opening entry's row is locked first, so two closes at the same moment
    queue up and the second one sees the first."""
    if not doc.pos_opening_entry:
        return
    frappe.db.get_value("POS Opening Entry", doc.pos_opening_entry, "name", for_update=True)
    other = frappe.db.get_value("POS Closing Entry", {"pos_opening_entry": doc.pos_opening_entry,
                                                      "docstatus": 1, "name": ["!=", doc.name]}, "name")
    if other:
        frappe.throw(frappe._("This shift was already closed by {0}. Nothing was banked twice.").format(other),
                     title=frappe._("Already closed"))


@frappe.whitelist()
def day_summary(pos_profile=None):
    """What closing would sweep up, so nobody closes a day blind."""
    shift = _open_shift_doc(pos_profile)
    if not shift:
        return {"open": False}

    invoices = frappe.get_all(
        "POS Invoice",
        filters={"docstatus": 1, "pos_profile": shift.pos_profile,
                 "posting_date": [">=", frappe.utils.getdate(shift.period_start_date)]},
        fields=["name", "grand_total", "customer"])
    open_orders = frappe.get_all(
        "Table Order",
        filters={"status": ["not in", ["Invoiced", "Cancelled"]], "show_in_pos": 1},
        fields=["name", "table", "amount"])

    return {
        "open": True,
        "shift": shift.name,
        "profile": shift.pos_profile,
        "opened_at": str(shift.period_start_date),
        "stale": frappe.utils.getdate(shift.period_start_date) < frappe.utils.getdate(),
        "invoices": len(invoices),
        "sales": round(sum(i.grand_total or 0 for i in invoices), 2),
        "open_checks": len(open_orders),
        "open_checks_value": round(sum(o.amount or 0 for o in open_orders), 2),
        "currency": frappe.db.get_value("Company", shift.company, "default_currency"),
    }


def _heal_waiter_links():
    """A waiter deleted from the desk leaves their name as a dead Link on every
    check they served, and closing the day re-saves each invoice — so the shift
    could never bank. Bring the record back, inactive, and the books hold."""
    live = set(frappe.get_all("Restaurant Waiter", pluck="name"))
    healed = []
    for doctype in ("POS Invoice", "Sales Invoice", "Table Order", "Restaurant Booking"):
        if not frappe.db.has_column(doctype, "waiter"):
            continue
        for row in frappe.get_all(doctype, filters={"waiter": ["is", "set"]},
                                  fields=["name", "waiter"]):
            if row.waiter in live:
                continue
            try:
                doc = frappe.get_doc({"doctype": "Restaurant Waiter", "waiter_name": row.waiter,
                                      "pin": "0000", "active": 0})
                doc.flags.ignore_permissions = True
                doc.insert(ignore_permissions=True)
                if doc.name != row.waiter:
                    frappe.rename_doc("Restaurant Waiter", doc.name, row.waiter, force=True)
                live.add(row.waiter)
                healed.append(row.waiter)
            except Exception:
                frappe.db.set_value(doctype, row.name, "waiter", None, update_modified=False)
                healed.append("%s (link cleared)" % row.waiter)
    return healed


@frappe.whitelist()
def close_day(pos_profile=None, force=0, counted=None):
    """Close the selling day: bank the shift so tomorrow can open a fresh one.

    Refuses while checks are still open unless told otherwise — those tables
    would be stranded on a closed shift with no way to bill them.
    """
    from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
        make_closing_entry_from_opening,
    )

    if not frappe.has_permission("POS Closing Entry", ptype="create"):
        frappe.throw(frappe._("Closing the day is the cashier's or manager's job."),
                     frappe.PermissionError)

    shift = _open_shift_doc(pos_profile)
    if not shift:
        return {"closed": None, "message": frappe._("The counter is already closed")}

    banked = _shift_closing(shift.name)  # rm_closing_once
    if banked:
        return _close_banked(banked, shift)

    summary = day_summary(pos_profile)
    if summary["open_checks"] and not int(force or 0):
        frappe.throw(frappe._("{0} check(s) are still open. Settle them first, or close anyway.")
                     .format(summary["open_checks"]))

    # rm_till_withdrawals: a till with activity must be read off the phone, not
    # assumed. The dialog marks it required; this refuses a blank that got past it.
    if counted is not None:
        given = frappe.parse_json(counted) if isinstance(counted, str) else (counted or {})
        missing = [r["mode_of_payment"] for r in day_float(pos_profile)
                   if not r["is_cash"] and (r["opening"] or r["sales"] or r["withdrawn"])
                   and given.get(r["mode_of_payment"]) in (None, "")]
        if missing:
            frappe.throw(frappe._("Type the {0} balance shown on the till before closing the day.")
                         .format(", ".join(missing)), title=frappe._("Balance needed"))

    _heal_series("POS Closing Entry", "POS-CLO%")
    healed = _heal_waiter_links()
    closing = make_closing_entry_from_opening(shift)
    _record_counted_drawer(closing, counted)
    closing.posting_date = frappe.utils.today()
    closing.posting_time = frappe.utils.nowtime()
    closing.period_end_date = frappe.utils.now_datetime()
    try:
        closing.insert(ignore_permissions=True)
        closing.submit()
    except Exception:
        # erpnext rolls the closing entry back and then fails to comment on it,
        frappe.log_error(title="close_day could not bank the shift")
        frappe.throw(frappe._(
            "The day could not be banked. Nothing was changed — the reason is in"
            " Error Log under 'close_day could not bank the shift'."))
    frappe.db.commit()

    # rm_kitchen_stock: every bill of the day has its stock issued, in the background
    # (all of them in "at the day's close" mode; any the per-bill job missed, otherwise)
    try:
        frappe.enqueue("restaurant_management.inventory.issue_at_close", queue="long",
                       enqueue_after_commit=True, job_id="rm_issue_at_close", deduplicate=True)
    except Exception:
        frappe.log_error(title="kitchen stock at close")

    swept = _end_of_day_sweep()

    # what the sweep could not touch: unpaid checks stay, and the till must be told
    left = frappe.get_all("Table Order", filters={"status": ["not in", ["Cancelled", "Invoiced"]]},
                          fields=["name", "table", "customer", "amount"], order_by="creation")
    tables = {t.name: t.description for t in frappe.get_all("Restaurant Object", filters={"type": "Table"},
                                                             fields=["name", "description"])}
    open_detail = [{"order": o.name, "table": tables.get(o.table, o.table), "customer": o.customer or "",
                    "amount": frappe.utils.flt(o.amount)} for o in left]
    # stamped on the closing entry so the day report prints a fact, not a re-query
    try:
        frappe.db.set_value("POS Closing Entry", closing.name, {
            "rm_unpaid_at_close": sum(o["amount"] for o in open_detail),
            "rm_unpaid_checks": len(open_detail),
            "rm_unpaid_list": "\n".join(
                "%s | %s | %s" % (o["table"] or "-", o["customer"] or "-",
                                  frappe.utils.fmt_money(o["amount"])) for o in open_detail)[:2000],
        }, update_modified=False)
    except Exception:
        frappe.log_error(title="stamp unpaid at close")

    variance = [{"mode_of_payment": r.mode_of_payment,
                 "expected": frappe.utils.flt(r.expected_amount),
                 "counted": frappe.utils.flt(r.closing_amount),
                 "difference": frappe.utils.flt(r.difference)}
                for r in closing.get("payment_reconciliation") or []]
    return {"closed": closing.name, "shift": shift.name, "waiters_restored": healed,
            "open_checks_detail": open_detail, "variance": variance,
            "invoices": summary["invoices"], "sales": summary["sales"],
            "open_checks_left": summary["open_checks"],
            "parties_closed": len(swept["parties_closed"]),
            "sections_cleared": len(swept["sections_cleared"])}


# ---- seats, not tables ------------------------------------------------------


def _party_fields():
    fields = ["name", "customer", "no_of_people", "reservation_time", "creation"]
    for optional in ("waiter", "seated_at"):
        if frappe.db.has_column("Restaurant Booking", optional):
            fields.append(optional)
    return fields


def parties_at(table):
    """Every party still sitting at a table, oldest first.

    Not time-boxed: seats are held until the check is paid or the party is
    released, because a two-hour window would offer occupied chairs.
    """
    rows = frappe.get_all(
        "Restaurant Booking",
        filters={"table": table, "status": "Open"},
        fields=_party_fields(),
        order_by="creation asc",
    )
    return [frappe._dict(r) for r in rows]


def _party_row(p, orders=None):
    waiter = p.get("waiter")
    row = {
        "booking": p.name,
        "guest": frappe.db.get_value("Customer", p.customer, "customer_name") or p.customer or "Guest",
        "customer": p.customer,
        "covers": int(p.no_of_people or 0),
        "waiter": waiter,
        "initials": _initials(waiter) if waiter else "",
        "colour": (frappe.db.get_value("Restaurant Waiter", waiter, "colour") or "#4b5563") if waiter else "#4b5563",
        "seated_at": str(p.get("seated_at") or p.get("reservation_time") or ""),
        "minutes": _waited_minutes(p.get("seated_at") or p.get("reservation_time")),
    }
    row["order"] = (orders or {}).get(p.name)
    return row


def _orders_by_booking(table):
    if not frappe.db.has_column("Table Order", "booking"):
        return {}
    return {
        o.booking: o.name
        for o in frappe.get_all(
            "Table Order",
            filters={"table": table, "booking": ["is", "set"],
                     "status": ["not in", ["Cancelled", "Invoiced"]]},
            fields=["name", "booking"],
        )
    }


def table_seats(table, doc=None):
    """capacity / occupied / free for one table, with the parties on it."""
    t = doc or frappe.db.get_value(
        "Restaurant Object", table,
        ["name", "description", "room", "company", "no_of_seats"], as_dict=True)
    if not t:
        frappe.throw(frappe._("Unknown table"))

    parties = parties_at(t.name)
    orders = _orders_by_booking(t.name)
    capacity = int(t.get("no_of_seats") or 0)
    occupied = sum(int(p.no_of_people or 0) for p in parties)
    rows = [_party_row(p, orders) for p in parties]

    # A check opened straight on the pad has unknown covers: take the whole table.
    if not parties and _table_busy(t.name, t.get("company")):
        occupied = capacity
        rows = [{"booking": None, "guest": frappe._("Open check"), "customer": None,
                 "covers": 0, "waiter": frappe.db.get_value("Restaurant Object", t.name, "waiter"),
                 "initials": "", "colour": "#4b5563", "seated_at": "", "minutes": 0,
                 "order": None, "unseated": True}]

    return {
        "table": t.name,
        "description": t.get("description") or t.name,
        "room": t.get("room"),
        "capacity": capacity,
        "occupied": occupied,
        # Unrecorded capacity reads as unknown, not as full.
        "free": max(capacity - occupied, 0) if capacity else None,
        "parties": rows,
    }


def heal_stale_markers(room=None):
	"""Upstream lets the pad attach a customer to a table without seating anyone,
	and shows it as a dot on the tile. With no open check and no party that name
	is a leftover: clear it so the tile reads what the floor knows. Three bulk
	queries, because this runs on every floor poll."""
	filters = {"type": "Table"}
	if room:
		filters["room"] = room
	marked = [r.name for r in frappe.get_all("Restaurant Object", filters=filters, fields=["name"],
											or_filters={"customer": ["is", "set"], "current_user": ["is", "set"]})]
	if not marked:
		return []
	# what the floor itself counts: a party is a booking in status Open; a check
	busy = {r.table for r in frappe.get_all("Table Order", fields=["table"], filters={
		"table": ["in", marked], "status": ["not in", ["Cancelled", "Invoiced", "Opened"]]})}
	busy |= {r.table for r in frappe.get_all("Restaurant Booking", fields=["table"], filters={
		"table": ["in", marked], "status": "Open"})}
	healed = [t for t in marked if t not in busy]
	for table in healed:
		frappe.db.set_value("Restaurant Object", table, {"customer": None, "current_user": None},
							update_modified=False)
	return healed


@frappe.whitelist()
def table_occupancy(room=None):
    """Seat counts for the whole floor, keyed by table — one call per repaint.

    Deliberately bulk: per-table lookups meant forty-odd queries a repaint, and
    the floor polls this, so it showed up as a slow floor.
    """
    try:
        heal_stale_markers(room)  # leftovers: a name with no check and no party
    except Exception:
        pass
    filters = {"type": "Table"}
    if room:
        filters["room"] = room

    tables = frappe.get_all(
        "Restaurant Object", filters=filters,
        fields=["name", "description", "room", "company", "no_of_seats", "waiter"])
    if not tables:
        return {}

    names = [t.name for t in tables]
    parties = frappe.get_all(
        "Restaurant Booking",
        filters={"table": ["in", names], "status": "Open"},
        fields=_party_fields() + ["table"],
        order_by="creation asc",
    )

    # A fresh check sits in status "Opened": it must link to its party, but it
    orders = frappe.get_all(
        "Table Order",
        filters={"table": ["in", names], "show_in_pos": 1,
                 "status": ["not in", ["Cancelled", "Invoiced"]]},
        fields=["name", "table", "status"] + (["booking"] if frappe.db.has_column("Table Order", "booking") else []),
    )

    customers = {c.name: c.customer_name for c in frappe.get_all(
        "Customer", filters={"name": ["in", list({p.customer for p in parties if p.customer})] or [""]},
        fields=["name", "customer_name"])}
    colours = {w.name: w.colour for w in frappe.get_all("Restaurant Waiter", fields=["name", "colour"])}

    by_table = {}
    for p in parties:
        by_table.setdefault(p.table, []).append(p)
    orders_by_booking, busy = {}, set()
    for o in orders:
        if o.status != "Opened":
            busy.add(o.table)
        if o.get("booking"):
            orders_by_booking[o.booking] = o.name

    out = {}
    for t in tables:
        rows = []
        capacity = int(t.get("no_of_seats") or 0)
        occupied = 0
        for p in by_table.get(t.name, []):
            occupied += int(p.no_of_people or 0)
            waiter = p.get("waiter")
            rows.append({
                "booking": p.name,
                "guest": customers.get(p.customer) or p.customer or "Guest",
                "customer": p.customer,
                "covers": int(p.no_of_people or 0),
                "waiter": waiter,
                "initials": _initials(waiter) if waiter else "",
                "colour": (colours.get(waiter) or "#4b5563") if waiter else "#4b5563",
                "seated_at": str(p.get("seated_at") or p.get("reservation_time") or ""),
                "minutes": _waited_minutes(p.get("seated_at") or p.get("reservation_time")),
                "order": orders_by_booking.get(p.name),
            })

        if not rows and t.name in busy:
            occupied = capacity
            rows = [{"booking": None, "guest": frappe._("Open check"), "customer": None,
                     "covers": 0, "waiter": t.get("waiter"), "initials": "", "colour": "#4b5563",
                     "seated_at": "", "minutes": 0, "order": None, "unseated": True}]

        out[t.name] = {
            "table": t.name,
            "description": t.get("description") or t.name,
            "room": t.get("room"),
            "capacity": capacity,
            "occupied": occupied,
            "free": max(capacity - occupied, 0) if capacity else None,
            "parties": rows,
        }
    return out


def free_seats(table):
    """Seats a party could still be put on. None when capacity is unrecorded."""
    return table_seats(table)["free"]


def _seats_or_throw(table, covers):
    """Refuse a party that does not fit in what is left of the table."""
    seats = table_seats(table)
    covers = int(covers or 0)
    if seats["free"] is None:
        return seats
    if covers > seats["free"]:
        if seats["occupied"]:
            frappe.throw(frappe._("{0} has {1} of {2} seats free — {3} won't fit.").format(
                seats["description"], seats["free"], seats["capacity"], covers))
        frappe.throw(frappe._("{0} seats {1}, not {2}.").format(
            seats["description"], seats["capacity"], covers))
    return seats


def _open_check(booking, table):
    """Open this party's own check, so a shared table bills as two."""
    try:
        order = frappe.get_doc("Restaurant Object", table.name).add_order()
    except Exception:
        # Seating must not fail because the pad refused a check.
        frappe.log_error(title="open check at seating")
        return None

    values = {"customer": booking.customer, "dinners": booking.no_of_people}
    if frappe.db.has_column("Table Order", "booking"):
        values["booking"] = booking.name
    if booking.get("waiter") and frappe.db.has_column("Table Order", "waiter"):
        values["waiter"] = booking.waiter

    frappe.db.set_value("Table Order", order.name, values, update_modified=False)
    frappe.db.commit()
    return order.name


@frappe.whitelist()
def parties(table):
    """The parties on one table, for the pad's 'whose check is this?' picker."""
    return table_seats(table)["parties"]


@frappe.whitelist()
def add_covers(booking, covers):
    """A party grew. Seats have to be there for the extra chairs."""
    doc = frappe.get_doc("Restaurant Booking", booking)
    extra = int(covers or 0)
    if extra <= 0:
        frappe.throw(frappe._("How many more guests?"))
    if doc.status != "Open":
        frappe.throw(frappe._("That party has already left"))

    seats = table_seats(doc.table)
    if seats["free"] is not None and extra > seats["free"]:
        frappe.throw(frappe._("Only {0} seat(s) free on {1}.").format(
            seats["free"], seats["description"]))

    doc.no_of_people = int(doc.no_of_people or 0) + extra
    doc.save(ignore_permissions=True)

    if frappe.db.has_column("Table Order", "booking"):
        for o in frappe.get_all("Table Order", filters={
                "booking": doc.name, "status": ["not in", ["Cancelled", "Invoiced"]]}):
            frappe.db.set_value("Table Order", o.name, "dinners", doc.no_of_people,
                                update_modified=False)
    frappe.db.commit()
    return table_seats(doc.table)


@frappe.whitelist()
def release_party(booking, status="Cancelled"):
    """Give a party's seats back without a sale — a walk-out, or a mis-seat."""
    doc = frappe.db.get_value("Restaurant Booking", booking, ["name", "table", "status"], as_dict=True)
    if not doc:
        frappe.throw(frappe._("Unknown party"))
    frappe.db.set_value("Restaurant Booking", booking,
                        {"status": status, "left_at": frappe.utils.now_datetime()},
                        update_modified=False)
    if doc.table and not parties_at(doc.table):
        frappe.db.set_value("Restaurant Object", doc.table,
                            {"customer": None, "current_user": None}, update_modified=False)
    frappe.db.commit()
    return table_seats(doc.table) if doc.table else {"table": None}


@frappe.whitelist()
def ticket_order(identifier):
    """The Table Order behind one kitchen-board item, for printing its ticket."""
    parent = frappe.db.get_value("Order Entry Item", {"identifier": identifier}, "parent")
    if not parent:
        frappe.throw(frappe._("That ticket no longer exists"))
    return parent


@frappe.whitelist()
def board_room():
    """The room the production centres live in — where a kitchen screen belongs."""
    return frappe.db.get_value("Restaurant Object", {"type": "Production Center"}, "room")


@frappe.whitelist()
def claim_party(booking, waiter, pin=None, token=None):
    """Give one party to a waiter. A shared table has one owner per party."""
    row = _authorised(waiter, pin, token)
    if not house_shift():
        frappe.throw(frappe._("The counter is closed. Open the day first."))
    doc = frappe.db.get_value("Restaurant Booking", booking, ["name", "table", "status"], as_dict=True)
    if not doc:
        frappe.throw(frappe._("Unknown party"))
    if doc.status != "Open":
        frappe.throw(frappe._("That party has already left"))

    frappe.db.set_value("Restaurant Booking", booking, "waiter", waiter, update_modified=False)
    if frappe.db.has_column("Table Order", "booking"):
        for o in frappe.get_all("Table Order", filters={
                "booking": booking, "status": ["not in", ["Cancelled", "Invoiced"]]}):
            frappe.db.set_value("Table Order", o.name, "waiter", waiter, update_modified=False)
    frappe.db.commit()

    return {"booking": booking, "waiter": waiter, "waiter_name": row.waiter_name,
            "initials": _initials(row.waiter_name), "table": doc.table}


# ---- opening the day -------------------------------------------------------


def _heal_series(doctype, like):
    """A naming counter behind a surviving document collides on insert; heal it
    against what actually exists before creating anything."""
    for series in frappe.db.sql_list("select name from tabSeries where name like %s", like):
        last = frappe.db.sql(
            "select max(cast(substring_index(name, '-', -1) as unsigned)) "
            "from `tab{0}` where name like %s".format(doctype), series + "%")[0][0] or 0
        frappe.db.sql("update tabSeries set current = greatest(current, %s) where name = %s",
                      (last, series))


def _default_profile():
    company = _company()
    return (frappe.db.get_value("POS Profile", {"company": company, "disabled": 0}, "name")
            or frappe.db.get_value("POS Profile", {"disabled": 0}, "name"))


@frappe.whitelist()
def opening_floats(pos_profile=None):
    """The float rows a manager counts into the drawer before service."""
    profile = pos_profile or _default_profile()
    if not profile:
        frappe.throw(frappe._("No POS Profile is set up"))
    prof = frappe.get_doc("POS Profile", profile)
    modes = [p.mode_of_payment for p in prof.payments] or ["Cash"]
    # a drawer holds a float, a till holds a balance: same sum, different words
    cash = {m.name for m in frappe.get_all("Mode of Payment", filters={"type": "Cash"},
                                           fields=["name"])}
    return {
        "profile": prof.name,
        "company": prof.company,
        "currency": frappe.db.get_value("Company", prof.company, "default_currency"),
        "modes": modes,
        "cash_modes": [m for m in modes if m in cash],
    }


@frappe.whitelist()
def open_day(pos_profile=None, balances=None):
    """Open the selling day with a counted float. Manager's act, never automatic."""
    # The insert below bypasses roles, so the door is guarded here instead.
    if not frappe.has_permission("POS Opening Entry", ptype="create"):
        frappe.throw(frappe._("Opening the day is the cashier's or manager's job."),
                     frappe.PermissionError)
    profile = pos_profile or _default_profile()
    if not profile:
        frappe.throw(frappe._("No POS Profile is set up"))

    standing = _open_shift_doc(profile)
    if standing and _shift_closing(standing.name):  # rm_closing_once
        _close_banked(_shift_closing(standing.name), standing)
        standing = _open_shift_doc(profile)
    if standing:
        if frappe.utils.getdate(standing.period_start_date) < frappe.utils.getdate():
            frappe.throw(frappe._("A shift from {0} is still open. Close the day first.").format(
                frappe.utils.formatdate(standing.period_start_date)))
        return {"opened": None, "shift": standing.name,
                "message": frappe._("The counter is already open")}

    if isinstance(balances, str):
        balances = frappe.parse_json(balances or "{}")
    balances = balances or {}

    prof = frappe.get_doc("POS Profile", profile)
    modes = [p.mode_of_payment for p in prof.payments] or ["Cash"]

    _heal_series("POS Opening Entry", "POS-OPE%")

    doc = frappe.get_doc({
        "doctype": "POS Opening Entry",
        "company": prof.company,
        "pos_profile": prof.name,
        "user": frappe.session.user,
        "period_start_date": frappe.utils.now_datetime(),
        "posting_date": frappe.utils.today(),
        "balance_details": [
            {"mode_of_payment": m, "opening_amount": frappe.utils.flt(balances.get(m) or 0)}
            for m in modes
        ],
    })
    doc.insert(ignore_permissions=True)
    doc.submit()
    frappe.db.commit()

    try:
        gaps = _overnight_gaps(doc)  # rm_till_withdrawals
    except Exception:
        frappe.log_error(title="overnight till gaps")
        gaps = []

    return {"opened": doc.name, "shift": doc.name, "profile": prof.name, "gaps": gaps,
            "float": sum(frappe.utils.flt(balances.get(m) or 0) for m in modes),
            "currency": frappe.db.get_value("Company", prof.company, "default_currency")}


def _overnight_gaps(shift):
    """rm_till_withdrawals: a till that opens lower than it last closed lost money
    in between. Withdrawals recorded for that window explain it; whatever they do
    not is reported, so the owner can record it while the SMS is still at hand.
    Cash is left out: the drawer float is reset by hand every morning."""
    cash = {m.name for m in frappe.get_all("Mode of Payment", filters={"type": "Cash"}, fields=["name"])}
    last = frappe.get_all("POS Closing Entry", filters={"docstatus": 1, "pos_profile": shift.pos_profile,
                                                       "period_end_date": ["<=", shift.period_start_date]},
                          fields=["name", "period_end_date"], order_by="period_end_date desc", limit=1)
    if not last:
        return []
    closed = {r.mode_of_payment: frappe.utils.flt(r.closing_amount) for r in frappe.get_all(
        "POS Closing Entry Detail", filters={"parent": last[0].name}, fields=["mode_of_payment", "closing_amount"])}
    gaps = []
    for row in shift.get("balance_details") or []:
        m = row.mode_of_payment
        if m in cash or m not in closed:
            continue
        recorded = _till_withdrawn(shift.company, m, last[0].period_end_date, shift.period_start_date)[0]
        unexplained = round(frappe.utils.flt(row.opening_amount) - (closed[m] - recorded), 2)
        if abs(unexplained) >= 1:
            gaps.append({"mode_of_payment": m, "closed_at": closed[m], "opening": frappe.utils.flt(row.opening_amount),
                         "recorded": recorded, "unexplained": unexplained})
    return gaps


def _end_of_day_sweep():
    """Close what service left behind: sections and parties are shift-long.

    A badge left on a table outlives the shift that granted it, and a party
    still open once the shift is banked has no way to be billed.
    """
    now = frappe.utils.now_datetime()
    left = []
    for b in frappe.get_all("Restaurant Booking", filters={"status": "Open"}, fields=["name"]):
        frappe.db.set_value("Restaurant Booking", b.name,
                            {"status": "Success", "left_at": now}, update_modified=False)
        left.append(b.name)

    cleared = []
    if frappe.db.has_column("Restaurant Object", "waiter"):
        for t in frappe.get_all("Restaurant Object",
                                filters={"type": "Table", "waiter": ["is", "set"]}, fields=["name"]):
            frappe.db.set_value("Restaurant Object", t.name, "waiter", None, update_modified=False)
            cleared.append(t.name)

    frappe.db.commit()
    return {"parties_closed": left, "sections_cleared": cleared}


@frappe.whitelist()
def floor_snapshot(room=None):
	"""Occupancy and waiter badges together. The floor repaints from both or neither,
	so asking for them separately buys nothing and costs a round trip."""
	return {"occupancy": table_occupancy(room), "holders": floor_waiters()}


@frappe.whitelist()
def floor_boot(pos_profile=None, room=None):
	"""Everything the floor needs to paint itself, in one round trip.

	On a link to Nairobi each call costs about 300ms of waiting against 50ms of work,
	so the number of trips is what a waiter feels, not the server. One slow or broken
	piece must not take the whole screen down: each is fetched behind its own guard and
	comes back null, letting the floor render what it has.
	"""
	out = {}
	for key, fn in (
		("shift", lambda: house_shift(pos_profile)),
		("day", lambda: day_summary(pos_profile)),
		("occupancy", lambda: table_occupancy(room)),
		("holders", lambda: floor_waiters()),
		("policy", lambda: waiter_policy()),
		("board_room", lambda: board_room()),
		("build", lambda: asset_version()),
		("delivery", lambda: delivery_room()),
	):
		try:
			out[key] = fn()
		except Exception:
			out[key] = None
			frappe.log_error(title="floor boot: %s" % key)
	return out

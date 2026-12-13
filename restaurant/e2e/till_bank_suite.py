import random
import string

import frappe
from restaurant_management import house
from restaurant_management.restaurant_management.doctype.till_withdrawal import till_withdrawal as tw

SETTINGS = "Restaurant Settings"
results = []


def ok(name, cond, detail=""):
	results.append(bool(cond))
	print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("   [%s]" % detail) if detail else ""))


def bank_setting():
	frappe.clear_document_cache(SETTINGS, SETTINGS)
	return frappe.db.get_single_value(SETTINGS, "rm_tw_bank_account")


def ledger(company, group, name):
	return frappe.get_doc({"doctype": "Account", "account_name": name, "company": company, "parent_account": group,
						   "account_type": "Bank", "is_group": 0}).insert(ignore_permissions=True).name


def chart(company, abbr, extra):
	"""Shape the chart like live's, where the M-Pesa till is itself a Bank ledger, plus `extra` real banks."""
	group = frappe.db.get_value("Account", {"company": company, "account_type": "Bank", "is_group": 1}, "name")
	for name in frappe.get_all("Account", pluck="name", filters={"company": company, "account_type": "Bank", "is_group": 0}):
		if name == "Bank - %s" % abbr:
			frappe.db.delete("Account", name)
		else:
			frappe.db.set_value("Account", name, "disabled", 1)
	till = ledger(company, group, "TW Suite M-Pesa")
	frappe.db.set_value("Mode of Payment Account", {"parent": "M-Pesa", "company": company}, "default_account", till)
	made = [ledger(company, group, n) for n in extra]
	frappe.db.set_single_value(SETTINGS, "rm_tw_bank_account", None)
	house._ensure_till_withdrawal_accounts()
	return till, group, made


def run():
	frappe.set_user("Administrator")
	company = tw.default_company()
	abbr = frappe.get_cached_value("Company", company, "abbr")
	try:
		till, group, _ = chart(company, abbr, [])
		bank = bank_setting()
		ok("with no bank ledger but the till's, the deploy makes one", bank == "Bank - %s" % abbr, bank)
		ok("as a Bank ledger under the company's bank group",
		   frappe.db.get_value("Account", bank, ["account_type", "is_group", "parent_account"]) == ("Bank", 0, group))
		ok("never the M-Pesa till itself", bank != till, till)

		before = frappe.db.count("Account", {"company": company, "account_type": "Bank"})
		house._ensure_till_withdrawal_accounts()
		ok("a second deploy changes nothing", bank_setting() == bank
		   and frappe.db.count("Account", {"company": company, "account_type": "Bank"}) == before)

		code = "TW" + "".join(random.choices(string.ascii_uppercase + string.digits, k=8))
		r = tw.record(amount=1000, transaction_cost=0, reference=code, purpose="Bank settlement",
					  mode_of_payment="M-Pesa", withdrawn_at=frappe.utils.now())
		doc = frappe.get_doc("Till Withdrawal", r["name"])
		ok("a Bank settlement records against that ledger", doc.account == bank, doc.account)
		legs = {(a.account, a.debit_in_account_currency, a.credit_in_account_currency)
				for a in frappe.get_doc("Journal Entry", r["journal_entry"]).accounts}
		ok("its journal entry moves the money from the till to the bank",
		   legs == {(bank, 1000, 0), (till, 0, 1000)}, legs)
		frappe.db.rollback()

		_, _, made = chart(company, abbr, ["TW Suite Bank"])
		ok("with one real bank ledger, the deploy picks it", bank_setting() == made[0], bank_setting())
		ok("and makes no ledger of its own", not frappe.db.exists("Account", "Bank - %s" % abbr))
		frappe.db.rollback()

		chart(company, abbr, ["TW Suite Bank", "TW Suite Bank 2"])
		ok("with several, it leaves the choice to the accountant", not bank_setting(), bank_setting())
		frappe.db.rollback()

		chosen = frappe.db.get_value("Account", {"company": company, "is_group": 0}, "name")
		frappe.db.set_single_value(SETTINGS, "rm_tw_bank_account", chosen)
		house._ensure_till_withdrawal_accounts()
		ok("an account someone chose is never overwritten", bank_setting() == chosen, bank_setting())
	finally:
		frappe.db.rollback()
		frappe.clear_cache()
	print("%d/%d passed" % (sum(results), len(results)))
	assert all(results), "till bank suite failed"

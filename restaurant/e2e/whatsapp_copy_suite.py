from urllib.parse import parse_qs, urlparse

import frappe
import requests
from frappe.email.doctype.notification.notification import evaluate_alert
from frappe.utils.password import get_decrypted_password, remove_encrypted_password, set_encrypted_password
from restaurant_management import house, whatsapp

SETTINGS = "Restaurant Settings"
SUBJECT = "WhatsApp copy suite: daily report"
EMAIL = "suite@wa-copy.invalid"
SAM = "254700000001"
MESSAGE = """
<h2>Etham Eatery: daily report</h2>
<p>{{ doc.name }}</p>
<table>
  <tr><td>Total sales</td><td>KES {{ doc.grand_total }}</td></tr>
  <tr><td>M-Pesa: expected 10, actual 9</td><td><b>SHORT 1</b></td></tr>
</table>
"""
results = []


def ok(name, cond, detail=""):
	results.append(bool(cond))
	print("%s  %s%s" % ("PASS" if cond else "FAIL", name, ("   [%s]" % detail) if detail else ""))


class FakeResponse:
	def __init__(self, status, body):
		self.status_code = status
		self.ok = status < 400
		self._body = body
		self.text = str(body)

	def json(self):
		return self._body


def refused(name, number):
	doc = frappe.get_doc("Notification", name)
	doc.rm_whatsapp_to = number
	try:
		doc.save(ignore_permissions=True)
		return False
	except frappe.ValidationError:
		return True


def fire(closing, alert, since, enqueue):
	jobs = []

	def capture(method, *args, **kwargs):
		if method == "restaurant_management.whatsapp.deliver":
			jobs.append(kwargs)
			return None
		return enqueue(method, *args, **kwargs)

	frappe.enqueue = capture
	try:
		evaluate_alert(frappe.get_doc("POS Closing Entry", closing), alert, "Submit")
	finally:
		frappe.enqueue = enqueue
	email = frappe.get_all("Email Queue", filters={"reference_name": closing, "creation": [">=", since]}, pluck="name")
	to = frappe.get_all("Email Queue Recipient", filters={"parent": ["in", email or [""]]}, pluck="recipient")
	frappe.db.delete("Email Queue Recipient", {"parent": ["in", email or [""]]})
	frappe.db.delete("Email Queue", {"name": ["in", email or [""]]})
	return jobs, to


def outgoing_account():
	return frappe.db.get_value("Email Account", {"default_outgoing": 1, "enable_outgoing": 1}, "name")


def comments(closing, since):
	return frappe.get_all("Comment", filters={"reference_doctype": "POS Closing Entry", "reference_name": closing,
											  "comment_type": "Info", "creation": [">=", since]}, pluck="content")


def run():
	frappe.set_user("Administrator")
	house.ensure_custom_fields()
	frappe.db.commit()
	ok("Notification has the WhatsApp numbers field",
	   frappe.db.exists("Custom Field", {"dt": "Notification", "fieldname": "rm_whatsapp_to"}))
	for f in ("rm_sozuri_project", "rm_sozuri_api_key", "rm_sozuri_channel"):
		ok("Restaurant Settings has %s" % f, frappe.db.exists("Custom Field", {"dt": SETTINGS, "fieldname": f}))

	closing = frappe.db.get_value("POS Closing Entry", {"docstatus": 1}, "name", order_by="creation desc")
	if not closing:
		print("CLOSE", house.close_day(force=1))
		frappe.db.commit()
		closing = frappe.db.get_value("POS Closing Entry", {"docstatus": 1}, "name", order_by="creation desc")
	ok("there is a submitted closing", closing, closing)
	print_format = next((f for f in ("Etham Z-Report", "Etham Day Report") if frappe.db.exists("Print Format", f)), None)

	before = {f: frappe.db.get_single_value(SETTINGS, f) for f in ("rm_sozuri_project", "rm_sozuri_channel")}
	key_before = get_decrypted_password(SETTINGS, SETTINGS, "rm_sozuri_api_key", raise_exception=False)
	since = frappe.utils.now()
	alert = frappe.get_doc({
		"doctype": "Notification", "name": SUBJECT, "subject": SUBJECT, "document_type": "POS Closing Entry",
		"event": "Submit", "channel": "Email", "enabled": 0, "message_type": "HTML", "message": MESSAGE,
		"attach_print": 1, "print_format": print_format, "recipients": [{"cc": EMAIL}],
	}).insert(ignore_permissions=True)
	share_keys = []
	dummy_account = None
	enqueue, post = frappe.enqueue, requests.post
	try:
		ok("a number in local format is refused", refused(alert.name, "0700000001"))
		ok("a number with + and spaces is accepted", not refused(alert.name, "+254 700 000 001"))
		ok("frappe loads Notification through the WhatsApp class",
		   type(frappe.get_doc("Notification", alert.name)).__module__ == "restaurant_management.whatsapp")

		if not outgoing_account():
			jobs, to = fire(closing, alert.name, since, enqueue)
			ok("with no outgoing email account the email fails, and the WhatsApp copy still goes",
			   not to and len(jobs) == 1, "%s / %d" % (to, len(jobs)))
			dummy_account = frappe.get_doc({
				"doctype": "Email Account", "name": "WhatsApp copy suite", "email_account_name": "WhatsApp copy suite", "email_id": EMAIL,
				"enable_outgoing": 1, "default_outgoing": 1, "smtp_server": "localhost", "smtp_port": 25,
				"no_smtp_authentication": 1,
			})
			dummy_account.db_insert()
			frappe.local.outgoing_email_account = {}

		jobs, to = fire(closing, alert.name, since, enqueue)
		ok("the email still goes out", EMAIL in to, to)
		ok("one WhatsApp copy is queued", len(jobs) == 1, len(jobs))
		job = jobs[0] if jobs else {}
		ok("it waits for the commit, on the short queue",
		   job.get("enqueue_after_commit") is True and job.get("queue") == "short")
		ok("to the number on the notification", job.get("numbers") == [SAM], job.get("numbers"))
		text = job.get("text") or ""
		print(text)
		ok("the text is the rendered message", closing in text and "*Etham Eatery: daily report*" in text)
		ok("cells read as one line, bold kept", "M-Pesa: expected 10, actual 9 · *SHORT 1*" in text)
		ok("the subject leads, since the message does not carry it", text.startswith("*%s*" % SUBJECT))
		document = job.get("document") or {}
		ok("the PDF goes as the closing's file", document.get("filename") == "%s.pdf" % closing, document.get("filename"))
		query = {k: v[0] for k, v in parse_qs(urlparse(document.get("url", "")).query).items()}
		ok("through frappe's print link with a share key",
		   "/api/method/frappe.utils.print_format.download_pdf" in document.get("url", "") and query.get("key"))
		ok("in the notification's print format", query.get("format") == print_format, query.get("format"))
		share_keys = frappe.get_all("Document Share Key", filters={"reference_docname": closing, "key": query.get("key")},
									pluck="name")
		frappe.db.commit()

		anonymous = requests.get(document.get("url", ""), timeout=120)
		ok("anyone holding the link gets the PDF, with no login",
		   anonymous.status_code == 200 and anonymous.content[:4] == b"%PDF",
		   "%s %s bytes" % (anonymous.status_code, len(anonymous.content)))
		keyless = requests.get(document.get("url", "").replace("key=" + query.get("key", ""), "key=wrong"), timeout=60)
		ok("a wrong key gets nothing", keyless.status_code != 200 or keyless.content[:4] != b"%PDF", keyless.status_code)

		frappe.db.set_single_value(SETTINGS, "rm_sozuri_project", "")
		remove_encrypted_password(SETTINGS, SETTINGS, "rm_sozuri_api_key")
		whatsapp.deliver(**{k: job[k] for k in ("notification", "reference_doctype", "reference_name", "numbers", "text", "document")})
		ok("with no Sozuri account it says so on the closing",
		   any("no Sozuri project" in c for c in comments(closing, since)))

		frappe.db.set_single_value(SETTINGS, "rm_sozuri_project", "etham")
		frappe.db.set_single_value(SETTINGS, "rm_sozuri_channel", "qr")
		set_encrypted_password(SETTINGS, SETTINGS, "suite-key", "rm_sozuri_api_key")
		sent = []

		def accept(url, json=None, headers=None, timeout=None):
			sent.append({"url": url, "json": json, "headers": headers})
			return FakeResponse(200, {"status": "accepted", "message": {"id": "X"}})

		requests.post = accept
		whatsapp.deliver(**{k: job[k] for k in ("notification", "reference_doctype", "reference_name", "numbers", "text", "document")})
		body = sent[0]["json"] if sent else {}
		ok("one Sozuri request per number", len(sent) == 1, len(sent))
		ok("to Sozuri's WhatsApp endpoint", sent and sent[0]["url"] == "https://sozuri.net/api/v1/whatsapp/messages")
		ok("with the project, channel and number",
		   body.get("project") == "etham" and body.get("channel") == "qr" and body.get("to") == SAM)
		ok("the PDF as a document, the text as its caption",
		   body.get("documentUrl") == document.get("url") and body.get("documentFilename") == document.get("filename")
		   and body.get("text") == text)
		headers = sent[0]["headers"] if sent else {}
		ok("signed with the API key", headers.get("Authorization") == "Bearer suite-key")
		ok("and an idempotency key, so a repeat is not sent twice",
		   headers.get("Idempotency-Key", "").startswith("rm-wa-") and len(headers["Idempotency-Key"]) <= 128)
		ok("the closing records it", any(c == "WhatsApp sent to %s" % SAM for c in comments(closing, since)))

		def refuse(url, json=None, headers=None, timeout=None):
			return FakeResponse(409, {"error": {"code": "channel_unavailable", "message": "WhatsApp is not connected."}})

		requests.post = refuse
		whatsapp.deliver(**{k: job[k] for k in ("notification", "reference_doctype", "reference_name", "numbers", "text", "document")})
		ok("a refusal is written on the closing with Sozuri's reason",
		   any(c == "WhatsApp to %s failed: WhatsApp is not connected." % SAM for c in comments(closing, since)))
	finally:
		frappe.enqueue, requests.post = enqueue, post
		frappe.db.set_single_value(SETTINGS, "rm_sozuri_project", before["rm_sozuri_project"] or "")
		frappe.db.set_single_value(SETTINGS, "rm_sozuri_channel", before["rm_sozuri_channel"] or "")
		if key_before:
			set_encrypted_password(SETTINGS, SETTINGS, key_before, "rm_sozuri_api_key")
		else:
			remove_encrypted_password(SETTINGS, SETTINGS, "rm_sozuri_api_key")
		frappe.db.delete("Comment", {"reference_name": closing, "comment_type": "Info", "creation": [">=", since],
									 "content": ["like", "WhatsApp%"]})
		frappe.db.delete("Communication", {"reference_name": closing, "subject": SUBJECT})
		for name in share_keys:
			frappe.delete_doc("Document Share Key", name, ignore_permissions=True)
		frappe.delete_doc("Notification", alert.name, ignore_permissions=True)
		if dummy_account:
			frappe.db.delete("Email Account", {"name": dummy_account.name})
			frappe.local.outgoing_email_account = {}
		frappe.db.commit()
	print("%d/%d passed" % (sum(results), len(results)))
	if not all(results):
		raise AssertionError("whatsapp copy suite failed")

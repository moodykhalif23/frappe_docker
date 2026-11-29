import hashlib
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlencode

import frappe
import requests
from frappe import _
from frappe.email.doctype.notification.notification import Notification as EmailNotification
from frappe.utils import add_days, get_url, nowdate
from frappe.utils.password import get_decrypted_password

SOZURI_MESSAGES = "https://sozuri.net/api/v1/whatsapp/messages"
SETTINGS = "Restaurant Settings"
CAPTION_LIMIT = 1024
LINK_DAYS = 7
CELL_SEPARATOR = " · "

NUMBERS_FIELD = {
	"fieldname": "rm_whatsapp_to",
	"fieldtype": "Small Text",
	"label": "Also send on WhatsApp to",
	"insert_after": "recipients",
	"depends_on": "eval:doc.channel=='Email'",
	"description": (
		"Numbers in international format, one per line, e.g. 254712345678. Each one gets the "
		"message as text with the PDF attached, sent from the Sozuri account in Restaurant Settings."
	),
}

SETTINGS_FIELDS = [
	{
		"fieldname": "rm_wa_section",
		"fieldtype": "Section Break",
		"label": "WhatsApp (Sozuri)",
		"insert_after": "rm_tw_charges_account",
		"description": "A notification that lists WhatsApp numbers sends its email to those numbers too, from this Sozuri account.",
	},
	{"fieldname": "rm_sozuri_project", "fieldtype": "Data", "label": "Sozuri project", "insert_after": "rm_wa_section"},
	{"fieldname": "rm_sozuri_api_key", "fieldtype": "Password", "label": "Sozuri API key", "insert_after": "rm_sozuri_project"},
	{
		"fieldname": "rm_sozuri_channel",
		"fieldtype": "Select",
		"options": "\nqr\nmeta",
		"label": "WhatsApp channel",
		"insert_after": "rm_sozuri_api_key",
		"description": (
			"Blank lets Sozuri choose. qr is the number linked by QR code and can send at any time. "
			"meta, the official number, only reaches someone who wrote to it in the last 24 hours."
		),
	},
]


class Notification(EmailNotification):
	def validate(self):
		super().validate()
		wrong = [n for n in whatsapp_numbers(self.get("rm_whatsapp_to")) if not is_international(n)]
		if wrong:
			frappe.throw(
				_("Write WhatsApp numbers in international format, e.g. 254712345678: {0}").format(", ".join(wrong))
			)

	def send_an_email(self, doc, context):
		super().send_an_email(doc, context)
		numbers = whatsapp_numbers(self.get("rm_whatsapp_to"))
		if not numbers:
			return
		try:
			queue_whatsapp_copy(self, doc, context, numbers)
		except Exception:
			self.log_error("WhatsApp copy not queued")


def whatsapp_numbers(value):
	cleaned = (re.sub(r"[\s()-]", "", part).lstrip("+") for part in re.split(r"[,;\n]", value or ""))
	return [n for n in cleaned if n]


def is_international(number):
	return number.isdigit() and not number.startswith("0") and 10 <= len(number) <= 15


def queue_whatsapp_copy(notification, doc, context, numbers):
	frappe.enqueue(
		"restaurant_management.whatsapp.deliver",
		queue="short",
		enqueue_after_commit=True,
		notification=notification.name,
		reference_doctype=doc.doctype,
		reference_name=doc.name,
		numbers=numbers,
		text=message_text(notification, context),
		document=report_link(notification, doc) if notification.attach_print else None,
	)


def message_text(notification, context):
	text = whatsapp_text(frappe.render_template(notification.message or "", context))
	subject = notification.subject or ""
	if "{" in subject:
		subject = frappe.render_template(subject, context)
	subject = subject.strip()
	if subject and subject not in text:
		text = ("*%s*\n\n%s" % (subject, text)).strip()
	return text


def report_link(notification, doc):
	attachment = notification.get_print(doc)
	query = {
		"doctype": doc.doctype,
		"name": doc.name,
		"key": doc.get_document_share_key(expires_on=add_days(nowdate(), LINK_DAYS)),
		"no_letterhead": 0 if attachment.get("print_letterhead") else 1,
	}
	print_format = attachment.get("print_format")
	if print_format:
		query["format"] = print_format
		generator = frappe.get_cached_value("Print Format", print_format, "pdf_generator")
		if generator:
			query["pdf_generator"] = generator
	if attachment.get("lang"):
		query["language"] = attachment["lang"]
	return {
		"url": get_url("/api/method/frappe.utils.print_format.download_pdf?" + urlencode(query)),
		"filename": "%s.pdf" % doc.name.replace(" ", "-").replace("/", "-"),
	}


def deliver(notification, reference_doctype, reference_name, numbers, text, document=None):
	doc = frappe.get_doc(reference_doctype, reference_name)
	project = frappe.db.get_single_value(SETTINGS, "rm_sozuri_project")
	api_key = get_decrypted_password(SETTINGS, SETTINGS, "rm_sozuri_api_key", raise_exception=False)
	if not (project and api_key):
		doc.add_comment("Info", _("WhatsApp copy not sent: Restaurant Settings has no Sozuri project or API key."))
		return
	channel = frappe.db.get_single_value(SETTINGS, "rm_sozuri_channel")
	for number in numbers:
		failure = None
		for message in messages(number, text, document):
			failure = post(message, project, api_key, channel, idempotency_key(notification, reference_name, message))
			if failure:
				break
		if failure:
			doc.add_comment("Info", _("WhatsApp to {0} failed: {1}").format(number, failure))
		else:
			doc.add_comment("Info", _("WhatsApp sent to {0}").format(number))


def messages(to, text, document):
	if not document:
		return [{"to": to, "text": text}] if text else []
	attached = {"to": to, "documentUrl": document["url"], "documentFilename": document["filename"]}
	if not text:
		return [attached]
	if len(text) <= CAPTION_LIMIT:
		return [dict(attached, text=text)]
	return [{"to": to, "text": text}, attached]


def idempotency_key(notification, reference_name, message):
	seed = json.dumps([notification, reference_name, message], sort_keys=True)
	return "rm-wa-" + hashlib.sha1(seed.encode("utf-8")).hexdigest()


def post(message, project, api_key, channel, key):
	body = dict(message, project=project)
	if channel:
		body["channel"] = channel
	headers = {"Authorization": "Bearer " + api_key, "Accept": "application/json", "Idempotency-Key": key}
	try:
		response = requests.post(SOZURI_MESSAGES, json=body, headers=headers, timeout=30)
	except requests.RequestException as e:
		frappe.log_error(title="WhatsApp send failed", message=str(e))
		return str(e)
	if response.ok:
		return None
	frappe.log_error(title="WhatsApp send refused", message="%s %s" % (response.status_code, response.text[:2000]))
	try:
		error = response.json().get("error") or {}
	except ValueError:
		error = {}
	return error.get("message") or "HTTP %s" % response.status_code


class _WhatsappText(HTMLParser):
	LINE = {"br", "tr", "li", "div"}
	PARAGRAPH = {"p", "table", "ul", "ol", "hr", "h1", "h2", "h3", "h4", "h5", "h6"}
	BOLD = {"b", "strong", "th", "h1", "h2", "h3", "h4", "h5", "h6"}
	HIDDEN = {"style", "script", "head", "title"}

	def __init__(self):
		super().__init__(convert_charrefs=True)
		self.buffers = [[]]
		self.bold = 0
		self.hidden = 0
		self.pending_break = 0
		self.row_has_text = False
		self.cell_waiting = False

	def text(self):
		return "".join("".join(b) for b in self.buffers)

	def handle_starttag(self, tag, attrs):
		if tag in self.HIDDEN:
			self.hidden += 1
		self.mark_break(tag)
		if tag == "tr":
			self.row_has_text = False
		if tag in ("td", "th"):
			self.cell_waiting = self.row_has_text
		if tag in self.BOLD:
			if not self.bold:
				self.flush_break()
				self.flush_cell()
				self.buffers.append([])
			self.bold += 1

	def handle_endtag(self, tag):
		if tag in self.BOLD and self.bold:
			self.bold -= 1
			if not self.bold:
				inner = "".join(self.buffers.pop()).strip()
				if inner:
					self.buffers[-1].append("*%s*" % inner)
		self.mark_break(tag)
		if tag in self.HIDDEN and self.hidden:
			self.hidden -= 1

	def handle_data(self, data):
		if self.hidden:
			return
		text = re.sub(r"\s+", " ", data)
		if not text.strip():
			if not self.pending_break:
				self.buffers[-1].append(" ")
			return
		self.flush_break()
		self.flush_cell()
		self.buffers[-1].append(text)
		self.row_has_text = True

	def mark_break(self, tag):
		if tag in self.PARAGRAPH:
			self.pending_break = 2
		elif tag in self.LINE:
			self.pending_break = max(self.pending_break, 1)

	def flush_break(self):
		if self.pending_break:
			self.buffers[-1].append("\n" * self.pending_break)
			self.pending_break = 0

	def flush_cell(self):
		if self.cell_waiting:
			self.buffers[-1].append(CELL_SEPARATOR)
			self.cell_waiting = False


def whatsapp_text(html):
	parser = _WhatsappText()
	parser.feed(html or "")
	parser.close()
	lines = [re.sub(r" {2,}", " ", line).strip() for line in parser.text().split("\n")]
	return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()

"""Address link and formatted address handling for Selling Blanket Orders and Sales Orders.

Runs from validate, so it covers form saves, mapped documents and API-created drafts:

1. Customer changed on a draft (affected flow only): clear addresses carried over
   from the previous customer.
2. Sync: keep each formatted address in step with its own selected Address.
3. On submit (affected flow only): require Buyer Address and resolvable details.
"""

import frappe
from frappe import _
from frappe.contacts.doctype.address.address import get_address_display
from frappe.utils import strip_html

# (address link field, formatted address field); the Buyer pair is always first.
BLANKET_ORDER_ADDRESS_PAIRS = (
	("customer_address", "address"),
	("shipping_address_name", "custom_shipping_address"),
	("notify_address_name", "notify_company_address"),
)

SALES_ORDER_ADDRESS_PAIRS = (
	("customer_address", "address_display"),
	("shipping_address_name", "shipping_address"),
	("custom_notify_address_name", "custom_notify_company_address"),
)

BUYER_ADDRESS_REQUIRED = "Please select Buyer / Customer Address before submitting."


def validate_blanket_order_addresses(doc):
	# Address fields are used by the Selling flow only; Purchasing BOs are left as they are.
	if doc.get("blanket_order_type") != "Selling":
		return
	clear_previous_customer_addresses(doc, BLANKET_ORDER_ADDRESS_PAIRS)
	sync_address_details(doc, BLANKET_ORDER_ADDRESS_PAIRS)
	validate_addresses_before_submit(doc, BLANKET_ORDER_ADDRESS_PAIRS)


def validate_sales_order_addresses(doc):
	from_selling_bo = is_from_selling_blanket_order(doc)
	if from_selling_bo:
		clear_previous_customer_addresses(doc, SALES_ORDER_ADDRESS_PAIRS)
	sync_address_details(doc, SALES_ORDER_ADDRESS_PAIRS)
	if from_selling_bo:
		validate_addresses_before_submit(doc, SALES_ORDER_ADDRESS_PAIRS)


def is_blank(value):
	"""True for empty text, including editor leftovers such as '<p><br></p>'."""
	return not strip_html(value or "").strip()


def is_editable_draft(doc):
	"""New or Draft document being saved or submitted, never one already submitted."""
	if doc.docstatus == 2:
		return False
	before = doc.get_doc_before_save()
	return not (before and before.docstatus != 0)


def is_from_selling_blanket_order(doc):
	"""Sales Order whose items are linked to a Selling Blanket Order."""
	blanket_orders = {row.blanket_order for row in doc.get("items") or [] if row.get("blanket_order")}
	if not blanket_orders:
		return False
	return bool(
		frappe.db.exists(
			"Blanket Order", {"name": ["in", list(blanket_orders)], "blanket_order_type": "Selling"}
		)
	)


def sync_address_details(doc, pairs):
	"""Keep each formatted address in step with its own selected Address.

	- Link cleared: clear only its own text.
	- Link changed, or text empty: rebuild the text from the selected Address.
	- Link unchanged and text present: keep it. It is the document's snapshot and
	  is not rewritten when the Address master is edited later.
	Each pair is independent; no party is used as a fallback for another.
	Documents that were already submitted are never touched.
	"""
	if not is_editable_draft(doc):
		return

	before = doc.get_doc_before_save()
	for link_field, detail_field in pairs:
		address_name = doc.get(link_field)

		if not address_name:
			if not is_blank(doc.get(detail_field)):
				doc.set(detail_field, "")
			continue

		link_changed = bool(before) and before.get(link_field) != address_name
		if not (link_changed or is_blank(doc.get(detail_field))):
			continue
		if not frappe.db.exists("Address", address_name):
			# Reported clearly by link validation or the submit check.
			continue
		doc.set(detail_field, get_address_display(address_name))


def clear_previous_customer_addresses(doc, pairs):
	"""When the customer changes on a draft, drop addresses carried over from the old customer.

	Only an address that was already selected before this save, is linked to the
	previous customer and is not linked to the new customer is cleared. Third-party
	addresses (not linked to the previous customer) and addresses chosen in this
	same save are kept. No same-customer rule is imposed.
	"""
	if not is_editable_draft(doc):
		return
	before = doc.get_doc_before_save()
	if not before or not before.get("customer") or before.get("customer") == doc.get("customer"):
		return

	cleared = []
	for link_field, detail_field in pairs:
		address_name = doc.get(link_field)
		if not address_name or before.get(link_field) != address_name:
			continue
		if is_linked_to_customer(address_name, before.customer) and not is_linked_to_customer(
			address_name, doc.get("customer")
		):
			doc.set(link_field, None)
			doc.set(detail_field, "")
			cleared.append(_(doc.meta.get_label(link_field)))

	if cleared:
		frappe.msgprint(
			_("Customer changed from {0} to {1}. Cleared {2}, which belonged to the previous customer. Please select again.").format(
				frappe.bold(before.customer), frappe.bold(doc.get("customer")), ", ".join(cleared)
			),
			alert=True,
		)


def is_linked_to_customer(address_name, customer):
	if not customer:
		return False
	return bool(
		frappe.db.exists(
			"Dynamic Link",
			{"parenttype": "Address", "parent": address_name, "link_doctype": "Customer", "link_name": customer},
		)
	)


def validate_addresses_before_submit(doc, pairs):
	"""On submit: Buyer Address required; every selected address must have its own details.

	Shipping and Notify stay optional. Draft saves are not affected.
	"""
	if doc.docstatus != 1 or not is_editable_draft(doc):
		return

	buyer_link = pairs[0][0]
	if not doc.get(buyer_link):
		frappe.throw(_(BUYER_ADDRESS_REQUIRED), title=_("Buyer Address Missing"))

	for link_field, detail_field in pairs:
		address_name = doc.get(link_field)
		if not address_name:
			continue
		label = _(doc.meta.get_label(link_field))
		if not frappe.db.exists("Address", address_name):
			frappe.throw(
				_("{0}: Address {1} could not be found. Please select a valid Address before submitting.").format(
					label, frappe.bold(address_name)
				)
			)
		if is_blank(doc.get(detail_field)):
			frappe.throw(
				_("{0}: the address details for {1} are empty. Please select the Address again before submitting.").format(
					label, frappe.bold(address_name)
				)
			)

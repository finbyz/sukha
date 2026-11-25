"""Address mapping, server sync and submit checks for Quotation -> Blanket Order -> Sales Order.

Run: bench --site <site> run-tests --module sukha.tests.test_address_sync
All records created here are rolled back by IntegrationTestCase.
"""

from unittest.mock import patch

import frappe
from frappe.contacts.doctype.address.address import get_address_display
from frappe.tests import IntegrationTestCase

from sukha.address_sync import (
	BLANKET_ORDER_ADDRESS_PAIRS,
	SALES_ORDER_ADDRESS_PAIRS,
	clear_previous_customer_addresses,
	sync_address_details,
	validate_addresses_before_submit,
	validate_sales_order_addresses,
)
from sukha.override.blanket_order import map_sales_order_addresses


def make_address(title, address_type, city, customer=None):
	address = frappe.get_doc(
		{
			"doctype": "Address",
			"address_title": title,
			"address_type": address_type,
			"address_line1": f"{title} line 1",
			"city": city,
			"country": "Chile",
			"gst_category": "Overseas",
			"links": [{"link_doctype": "Customer", "link_name": customer}] if customer else [],
		}
	)
	address.insert(ignore_permissions=True)
	return address.name


def new_doc(doctype, before=None, **values):
	"""In-memory document; `before` simulates the saved version (doc_before_save)."""
	doc = frappe.new_doc(doctype)
	doc.update(values)
	if before is not None:
		previous = frappe.copy_doc(doc)
		previous.update(before)
		previous.docstatus = before.get("docstatus", 0)
		doc._doc_before_save = previous
	return doc


class TestAddressSync(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		customers = frappe.get_all("Customer", filters={"disabled": 0}, pluck="name", limit=2)
		if len(customers) < 2:
			raise cls.skipTest(cls, "Needs two enabled Customers")
		cls.customer_1, cls.customer_2 = customers
		# Buyer, Consignee and Notify are different parties, as in the reported cases.
		cls.buyer = make_address("Test Buyer Houston", "Billing", "Houston", cls.customer_1)
		cls.buyer_2 = make_address("Test Buyer Two", "Billing", "Dallas", cls.customer_1)
		cls.shipping = make_address("Test Consignee Chile", "Shipping", "Santiago", cls.customer_2)
		cls.notify = make_address("Test Notify Durban", "Shipping", "Durban")

	# ---------------- mapping: Quotation -> Blanket Order ----------------

	def run_quotation_mapping(self, source, target_values=None):
		from sukha.doc_events import quotation

		captured = {}

		def fake_mapper(from_doctype, from_docname, table_maps, target_doc=None, postprocess=None):
			captured["table_maps"] = table_maps
			target = frappe.new_doc("Blanket Order")
			target.update(target_values or {})
			postprocess(source, target)
			return target

		with patch.object(quotation, "get_mapped_doc", side_effect=fake_mapper):
			target = quotation.make_blanket_order("QTN-TEST")
		return target, captured["table_maps"]

	def quotation(self, **values):
		source = frappe.new_doc("Quotation")
		source.update({"quotation_to": "Customer", "party_name": self.customer_1, **values})
		return source

	def test_quotation_to_bo_maps_links_and_details(self):
		bo, table_maps = self.run_quotation_mapping(
			self.quotation(customer_address=self.buyer, shipping_address_name=self.shipping)
		)
		self.assertEqual(bo.customer_address, self.buyer)
		self.assertEqual(bo.address, get_address_display(self.buyer))
		self.assertEqual(bo.shipping_address_name, self.shipping)
		self.assertEqual(bo.custom_shipping_address, get_address_display(self.shipping))
		self.assertFalse(bo.notify_address_name)
		self.assertFalse(bo.notify_company_address)
		self.assertIn("customer_address", table_maps["Quotation"]["field_no_map"])
		self.assertIn("shipping_address_name", table_maps["Quotation"]["field_no_map"])

	def test_quotation_to_bo_no_shipping_does_not_use_buyer(self):
		bo, _ = self.run_quotation_mapping(self.quotation(customer_address=self.buyer))
		self.assertFalse(bo.shipping_address_name)
		self.assertFalse(bo.custom_shipping_address)

	def test_quotation_to_bo_keeps_target_override(self):
		bo, _ = self.run_quotation_mapping(
			self.quotation(customer_address=self.buyer, shipping_address_name=self.shipping),
			target_values={"shipping_address_name": self.notify},
		)
		self.assertEqual(bo.shipping_address_name, self.notify)
		self.assertEqual(bo.custom_shipping_address, get_address_display(self.notify))

	# ---------------- mapping: Blanket Order -> Sales Order ----------------

	def test_bo_to_so_maps_three_independent_addresses(self):
		bo = new_doc(
			"Blanket Order",
			customer_address=self.buyer,
			address="BO BUYER SNAPSHOT",
			shipping_address_name=self.shipping,
			custom_shipping_address="",
			notify_address_name=self.notify,
			notify_company_address="BO NOTIFY SNAPSHOT",
		)
		so = frappe.new_doc("Sales Order")
		map_sales_order_addresses(bo, so)
		self.assertEqual(so.customer_address, self.buyer)
		self.assertEqual(so.address_display, "BO BUYER SNAPSHOT")
		self.assertEqual(so.shipping_address_name, self.shipping)
		self.assertEqual(so.shipping_address, get_address_display(self.shipping))
		self.assertEqual(so.custom_notify_address_name, self.notify)
		self.assertEqual(so.custom_notify_company_address, "BO NOTIFY SNAPSHOT")

	def test_bo_to_so_blank_notify_stays_blank(self):
		bo = new_doc("Blanket Order", customer_address=self.buyer, shipping_address_name=self.shipping)
		so = frappe.new_doc("Sales Order")
		map_sales_order_addresses(bo, so)
		self.assertFalse(so.custom_notify_address_name)
		self.assertFalse(so.custom_notify_company_address)

	def test_bo_mapper_adds_addresses_only_for_sales_order(self):
		from sukha.override import blanket_order

		source = new_doc("Blanket Order", customer=self.customer_1, notify_address_name=self.notify)

		def fake_mapper(from_doctype, from_docname, table_maps, *args, **kwargs):
			target_doctype = table_maps["Blanket Order"]["doctype"]
			target = frappe.new_doc(target_doctype)
			table_maps["Blanket Order"]["postprocess"](source, target, None)
			return target

		with patch.object(blanket_order, "get_mapped_doc", side_effect=fake_mapper):
			so = blanket_order.make_order("BO-TEST", "Sales Order")
			quotation = blanket_order.make_order("BO-TEST", "Quotation")
		self.assertEqual(so.custom_notify_address_name, self.notify)
		self.assertFalse(quotation.get("custom_notify_address_name"))
		self.assertEqual(quotation.party_name, self.customer_1)

	# ---------------- server sync on save ----------------

	def test_new_draft_with_blank_details_is_filled(self):
		so = new_doc(
			"Sales Order",
			customer_address=self.buyer,
			shipping_address_name=self.shipping,
			custom_notify_address_name=self.notify,
			shipping_address="<p><br></p>",
		)
		sync_address_details(so, SALES_ORDER_ADDRESS_PAIRS)
		self.assertEqual(so.address_display, get_address_display(self.buyer))
		self.assertEqual(so.shipping_address, get_address_display(self.shipping))
		self.assertEqual(so.custom_notify_company_address, get_address_display(self.notify))

	def test_changed_link_rebuilds_and_cleared_link_clears_only_itself(self):
		so = new_doc(
			"Sales Order",
			before={"customer_address": self.buyer, "shipping_address_name": self.shipping},
			customer_address=self.buyer_2,
			address_display="old buyer text",
			shipping_address_name=None,
			shipping_address="old shipping text",
			custom_notify_address_name=self.notify,
			custom_notify_company_address="NOTIFY SNAPSHOT",
		)
		sync_address_details(so, SALES_ORDER_ADDRESS_PAIRS)
		self.assertEqual(so.address_display, get_address_display(self.buyer_2))
		self.assertEqual(so.shipping_address, "")
		self.assertFalse(so.shipping_address_name)
		self.assertEqual(so.custom_notify_company_address, "NOTIFY SNAPSHOT")

	def test_unrelated_save_keeps_snapshot(self):
		bo = new_doc(
			"Blanket Order",
			before={"customer_address": self.buyer},
			blanket_order_type="Selling",
			customer_address=self.buyer,
			address="HISTORIC SNAPSHOT",
		)
		sync_address_details(bo, BLANKET_ORDER_ADDRESS_PAIRS)
		self.assertEqual(bo.address, "HISTORIC SNAPSHOT")

	def test_submitted_document_is_not_touched(self):
		so = new_doc(
			"Sales Order",
			before={"customer_address": self.buyer, "docstatus": 1},
			customer_address=self.buyer_2,
			address_display="SUBMITTED TEXT",
		)
		so.docstatus = 1
		sync_address_details(so, SALES_ORDER_ADDRESS_PAIRS)
		self.assertEqual(so.address_display, "SUBMITTED TEXT")

	# ---------------- customer change on a draft ----------------

	def test_customer_change_clears_old_customer_address_keeps_third_party(self):
		bo = new_doc(
			"Blanket Order",
			before={
				"customer": self.customer_1,
				"customer_address": self.buyer,
				"notify_address_name": self.notify,
			},
			blanket_order_type="Selling",
			customer=self.customer_2,
			customer_address=self.buyer,
			address="old customer text",
			notify_address_name=self.notify,
			notify_company_address="third party text",
		)
		clear_previous_customer_addresses(bo, BLANKET_ORDER_ADDRESS_PAIRS)
		self.assertFalse(bo.customer_address)
		self.assertEqual(bo.address, "")
		self.assertEqual(bo.notify_address_name, self.notify)
		self.assertEqual(bo.notify_company_address, "third party text")

	def test_customer_change_keeps_address_chosen_in_same_save(self):
		bo = new_doc(
			"Blanket Order",
			before={"customer": self.customer_1, "customer_address": self.buyer},
			blanket_order_type="Selling",
			customer=self.customer_2,
			customer_address=self.buyer_2,
		)
		clear_previous_customer_addresses(bo, BLANKET_ORDER_ADDRESS_PAIRS)
		self.assertEqual(bo.customer_address, self.buyer_2)

	# ---------------- submit checks ----------------

	def submitting(self, doctype, **values):
		doc = new_doc(doctype, before={"docstatus": 0}, **values)
		doc.docstatus = 1
		return doc

	def test_submit_without_buyer_is_blocked(self):
		bo = self.submitting("Blanket Order", blanket_order_type="Selling", shipping_address_name=self.shipping)
		with self.assertRaisesRegex(frappe.ValidationError, "Buyer / Customer Address"):
			validate_addresses_before_submit(bo, BLANKET_ORDER_ADDRESS_PAIRS)

	def test_draft_without_buyer_can_save(self):
		bo = new_doc("Blanket Order", blanket_order_type="Selling")
		validate_addresses_before_submit(bo, BLANKET_ORDER_ADDRESS_PAIRS)

	def test_submit_with_optional_shipping_and_notify_blank_passes(self):
		so = self.submitting(
			"Sales Order", customer_address=self.buyer, address_display=get_address_display(self.buyer)
		)
		validate_addresses_before_submit(so, SALES_ORDER_ADDRESS_PAIRS)

	def test_submit_with_selected_address_missing_details_fails(self):
		so = self.submitting(
			"Sales Order",
			customer_address=self.buyer,
			address_display="buyer",
			custom_notify_address_name=self.notify,
			custom_notify_company_address="",
		)
		with self.assertRaisesRegex(frappe.ValidationError, "address details"):
			validate_addresses_before_submit(so, SALES_ORDER_ADDRESS_PAIRS)

	def test_submit_with_unknown_address_fails(self):
		so = self.submitting(
			"Sales Order", customer_address="No Such Address-Billing", address_display="text"
		)
		with self.assertRaisesRegex(frappe.ValidationError, "could not be found"):
			validate_addresses_before_submit(so, SALES_ORDER_ADDRESS_PAIRS)

	def test_unrelated_sales_order_submit_is_not_blocked(self):
		# No blanket_order on items: not in the affected flow, so no Buyer requirement.
		so = self.submitting("Sales Order")
		so.append("items", {"item_code": "ANY"})
		validate_sales_order_addresses(so)

	def test_bo_linked_sales_order_submit_requires_buyer(self):
		so = self.submitting("Sales Order")
		so.append("items", {"item_code": "ANY", "blanket_order": "BO-TEST"})
		with patch("sukha.address_sync.is_from_selling_blanket_order", return_value=True):
			with self.assertRaisesRegex(frappe.ValidationError, "Buyer / Customer Address"):
				validate_sales_order_addresses(so)

	def test_different_parties_are_not_restricted(self):
		so = self.submitting(
			"Sales Order",
			customer=self.customer_1,
			customer_address=self.buyer,
			shipping_address_name=self.shipping,
			custom_notify_address_name=self.notify,
		)
		sync_address_details(so, SALES_ORDER_ADDRESS_PAIRS)
		validate_addresses_before_submit(so, SALES_ORDER_ADDRESS_PAIRS)
		self.assertNotEqual(so.shipping_address, so.address_display)
		self.assertNotEqual(so.custom_notify_company_address, so.address_display)

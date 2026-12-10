import json
import frappe
from frappe import _
from frappe.utils import flt, getdate
from frappe.model.mapper import get_mapped_doc
from frappe.contacts.doctype.address.address import get_address_display
from erpnext.stock.get_item_details import get_item_defaults
from erpnext.setup.utils import get_exchange_rate
from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals
from erpnext.controllers.accounts_controller import get_taxes_and_charges
from erpnext.manufacturing.doctype.blanket_order.blanket_order import BlanketOrder
from sukha.address_sync import validate_blanket_order_addresses
from sukha.blanket_order_rows import get_bo_rows, get_row_ordered_qty


TAX_AMOUNT_FIELDS = (
    "net_amount", "tax_amount", "total", "tax_amount_after_discount_amount",
    "base_net_amount", "base_tax_amount", "base_total",
    "base_tax_amount_after_discount_amount",
)


def calculate_blanket_order_taxes(doc):
    """Calculate selling taxes with the same engine used by Quotation."""
    if doc.blanket_order_type != "Selling":
        return

    quotation = frappe.new_doc("Quotation")
    quotation.company = doc.company
    quotation.currency = doc.currency
    quotation.conversion_rate = doc.conversion_rate
    quotation.tax_category = doc.tax_category
    quotation.taxes_and_charges = doc.taxes_and_charges
    quotation.transaction_date = doc.order_date or doc.from_date
    quotation.quotation_to = "Customer"
    quotation.party_name = doc.customer

    for item in doc.get("items") or []:
        quotation.append("items", {
            "item_code": item.item_code,
            "item_name": item.item_name,
            "qty": item.qty,
            "rate": item.rate,
            "uom": item.get("uom"),
        })

    for tax in doc.get("taxes") or []:
        quotation.append("taxes", tax.as_dict())

    if quotation.items:
        calculate_taxes_and_totals(quotation)
    else:
        for tax in quotation.taxes:
            for field in TAX_AMOUNT_FIELDS:
                tax.set(field, 0)
        quotation.total_taxes_and_charges = 0
        quotation.base_total_taxes_and_charges = 0

    for source, calculated in zip(doc.get("taxes") or [], quotation.taxes):
        for field in TAX_AMOUNT_FIELDS:
            source.set(field, calculated.get(field))

    doc.total_taxes_and_charges = quotation.total_taxes_and_charges or 0
    doc.base_total_taxes_and_charges = quotation.base_total_taxes_and_charges or 0


@frappe.whitelist()
def preview_blanket_order_taxes(doc):
    """Return current tax amounts for live form updates without saving."""
    doc = frappe.get_doc(frappe.parse_json(doc))
    doc.check_permission("create" if doc.is_new() else "write")
    calculate_blanket_order_taxes(doc)
    return {
        "taxes": [{field: row.get(field) for field in TAX_AMOUNT_FIELDS} for row in doc.get("taxes") or []],
        "total_taxes_and_charges": doc.get("total_taxes_and_charges") or 0,
        "base_total_taxes_and_charges": doc.get("base_total_taxes_and_charges") or 0,
    }


@frappe.whitelist()
def apply_price_list(
    doc,
    item_name=None,
    reset_party_values=False,
    reset_plc_conversion_rate=False,
    reset_conversion_rate=False,
    reset_rate=False,
):
    """ERPNext's Blanket Order price-list refresh, but rows priced from a Quotation or Cost Sheet
    keep their agreed Rate. The price-list rate is still shown in Price List Rate. A row whose
    Rate is empty (new row, or item changed) still takes the price-list rate."""
    from erpnext.manufacturing.doctype.blanket_order import blanket_order_pricing

    result = blanket_order_pricing.apply_price_list(
        doc=doc,
        item_name=item_name,
        reset_party_values=reset_party_values,
        reset_plc_conversion_rate=reset_plc_conversion_rate,
        reset_conversion_rate=reset_conversion_rate,
        reset_rate=reset_rate,
    )

    rows = {row.get("name"): row for row in (frappe.parse_json(doc).get("items") or [])}
    for child in result.get("children") or []:
        row = rows.get(child.get("name")) or {}
        if flt(row.get("rate")) and (row.get("custom_quotation_item") or row.get("custom_cost_sheet")):
            child.pop("rate", None)
            child.pop("base_rate", None)
    return result


# (blanket order link, blanket order formatted field, sales order link, sales order formatted field)
BO_TO_SO_ADDRESS_MAP = (
	("customer_address", "address", "customer_address", "address_display"),
	("shipping_address_name", "custom_shipping_address", "shipping_address_name", "shipping_address"),
	("notify_address_name", "notify_company_address", "custom_notify_address_name", "custom_notify_company_address"),
)


def map_sales_order_addresses(source_doc, target_doc):
	"""Copy Buyer, Shipping and Notify address from a Blanket Order to a new Sales Order.

	Field names differ between the two DocTypes, so get_mapped_doc does not copy the
	formatted text. The BO text is kept as the snapshot so PI and SI match; it is
	rebuilt from the selected Address only when the BO text is empty. Each party is
	independent: a blank link stays blank, with no fallback to another party.
	"""
	for bo_link, bo_detail, so_link, so_detail in BO_TO_SO_ADDRESS_MAP:
		address_name = source_doc.get(bo_link)
		target_doc.set(so_link, address_name)
		if not address_name:
			target_doc.set(so_detail, "")
			continue
		target_doc.set(so_detail, source_doc.get(bo_detail) or get_address_display(address_name))


@frappe.whitelist()
def make_order(source_name, target_doctype=None, selected_items=None, country=None):
	doctype = target_doctype
	if not doctype:
		doctype = frappe.flags.args.doctype if frappe.flags.args else None
	if not doctype:
		doctype = frappe.form_dict.get("doctype")
	if not doctype:
		frappe.throw("Target DocType is required")

	if selected_items and isinstance(selected_items, str):
		selected_items = json.loads(selected_items)
	selected_items = set(selected_items) if selected_items else None

	def update_doc(source_doc, target_doc, source_parent):
		if doctype == "Quotation":
			target_doc.quotation_to = "Customer"
			target_doc.party_name = source_doc.customer
		if not target_doc.payment_terms_template:
			target_doc.payment_terms_template = source_doc.payment_terms_template
		# Copy currency and conversion rate to target document
		target_doc.custom_pi_no = source_name
		if hasattr(source_doc, "currency"):
			target_doc.currency = source_doc.currency
		if hasattr(source_doc, "conversion_rate"):
			target_doc.conversion_rate = source_doc.conversion_rate
		if doctype == "Sales Order":
			map_sales_order_addresses(source_doc, target_doc)

	def update_item(source, target, source_parent):
		target_qty = source.get("qty") - source.get("ordered_qty")
		target.qty = target_qty if flt(target_qty) >= 0 else 0
		target.rate = source.get("rate")
		target.blanket_order_rate = source.get("rate")
		item = get_item_defaults(target.item_code, source_parent.company)
		if item:
			target.item_name = item.get("item_name")
			target.description = item.get("description")
			target.uom = item.get("stock_uom")
			target.against_blanket_order = 1
			target.blanket_order = source_name

	def item_condition(item):
		if selected_items is not None and item.name not in selected_items:
			return False
		return not (flt(item.qty)) or (flt(item.qty) - flt(item.ordered_qty)) > 0

	def update_item_payment_schedule(source_item, target_item, source_parent):
		target_item.due_date = source_item.due_date
		target_item.invoice_portion = source_item.invoice_portion
		target_item.due_date_based_on = source_item.due_date_based_on
		target_item.payment_amount = source_item.payment_amount
		target_item.description = source_item.description

	target_doc = get_mapped_doc(
		"Blanket Order",
		source_name,
		{
			"Blanket Order": {
				"doctype": doctype,
				"postprocess": update_doc,
				# The PI series (MFG-BLR-) is not valid for Sales Order / Quotation / Purchase Order.
				"field_no_map": ["naming_series"],
			},
			"Blanket Order Item": {
				"doctype": doctype + " Item",
				"field_map": {
					"rate": "blanket_order_rate",
					"parent": "blanket_order",
					"name": "custom_blanket_order_item",
					"base_rate": "base_rate",
					"custom_cost_sheet": "custom_cost_sheet",
				},
				"postprocess": update_item,
				"condition": item_condition,
			},
			"Payment Schedule": {
				"doctype": "Payment Schedule",
				"field_no_map": ["name"],
				"postprocess": update_item_payment_schedule,
			}
		},
	)

	if target_doc.doctype == "Purchase Order":
		target_doc.set_missing_values()

	return target_doc


class CustomBlanketOrder(BlanketOrder):
	"""Extended Blanket Order with currency handling similar to Quotation"""
	
	def validate(self):
		# Call parent validate
		super().validate()
		# Add currency-specific validation
		self.set_price_list_and_exchange_rate()
		self.check_conversion_rate()
		self.calculate_base_rate()
		if self.blanket_order_type == "Selling" and self.taxes_and_charges and not self.get("taxes"):
			for tax in get_taxes_and_charges("Sales Taxes and Charges Template", self.taxes_and_charges):
				self.append("taxes", tax)
		calculate_blanket_order_taxes(self)
		validate_blanket_order_addresses(self)
  
	def validate_duplicate_items(self):
		# Selling PIs may repeat an Item Code; Sales Orders link to the exact PI row.
		# Purchasing keeps the standard rule because Purchase Orders still match by Item Code.
		if self.blanket_order_type != "Selling":
			super().validate_duplicate_items()

	def update_ordered_qty(self):
		if self.blanket_order_type != "Selling":
			return super().update_ordered_qty()

		ordered = get_row_ordered_qty(self.name, get_bo_rows(self.name))
		for d in self.items:
			d.db_set("ordered_qty", ordered.get(d.name, 0))
   
	def set_price_list_and_exchange_rate(self):
		"""Set currency and conversion rate similar to Quotation"""
		if self.blanket_order_type == "Selling" and self.customer:
			# Get customer default currency
			customer_currency = frappe.db.get_value("Customer", self.customer, "default_currency")
			if customer_currency:
				self.currency = customer_currency
		elif self.blanket_order_type == "Purchasing" and self.supplier:
			# Get supplier default currency
			supplier_currency = frappe.db.get_value("Supplier", self.supplier, "default_currency")
			if supplier_currency:
				self.currency = supplier_currency

		# If currency not set, use company currency
		if not self.currency:
			self.currency = frappe.db.get_value("Company", self.company, "default_currency")

		# Get transaction date
		transaction_date = self.transaction_date if hasattr(self, "transaction_date") and self.transaction_date else self.from_date

		# Set conversion rate if not already set
		if self.currency and not self.conversion_rate:
			if self.currency == frappe.db.get_value("Company", self.company, "default_currency"):
				self.conversion_rate = 1.0
			else:
				self.conversion_rate = get_exchange_rate(
					self.currency,
					frappe.db.get_value("Company", self.company, "default_currency"),
					transaction_date,
					"for_selling" if self.blanket_order_type == "Selling" else "for_buying"
				)

	def check_conversion_rate(self):
		"""Validate conversion rate similar to AccountsController"""
		if not self.conversion_rate:
			frappe.throw(_("Conversion rate cannot be 0"))

		company_currency = frappe.db.get_value("Company", self.company, "default_currency")
		if self.currency == company_currency and flt(self.conversion_rate) != 1.00:
			frappe.throw(_("Conversion rate must be 1.00 if document currency is same as company currency"))

		if self.currency != company_currency and flt(self.conversion_rate) == 1.00:
			frappe.msgprint(
				_("Conversion rate is 1.00, but document currency is different from company currency")
			)

	def calculate_base_rate(self):
		"""Calculate base rate (company currency) for items"""
		company_currency = frappe.db.get_value("Company", self.company, "default_currency")
		for item in self.items:
			if item.rate and self.conversion_rate:
				item.base_rate = flt(item.rate * self.conversion_rate)
			elif self.currency == company_currency:
				item.base_rate = item.rate
			else:
				item.base_rate = 0

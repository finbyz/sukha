"""Custom fields for repeated Item Codes on Quotation -> PI (Blanket Order) -> SO -> DN / SI.

Run from patch sukha.patches.repeated_item_row_lineage. The same definitions are kept in
fixtures/custom_field.json so a later fixture sync does not revert them.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def _ref(label, insert_after, description):
	return {
		"fieldname": "",
		"label": label,
		"fieldtype": "Data",
		"insert_after": insert_after,
		"read_only": 1,
		"print_hide": 1,
		"report_hide": 1,
		"no_copy": 0,
		"search_index": 1,
		"description": description,
		"module": "Sukha",
	}


def _with(fieldname, base):
	return {**base, "fieldname": fieldname}


def _packing_fields(dt):
	"""Same fieldnames as Sales Order Item, so the standard SO -> DN -> SI mappers copy them."""
	return [
		{
			"fieldname": "custom_packing_details",
			"label": "Packing Details",
			"fieldtype": "Section Break",
			"insert_after": "page_break",
			"collapsible": 1,
			"module": "Sukha",
		},
		{
			"fieldname": "custom_packing_type",
			"label": "Packing Type",
			"fieldtype": "Link",
			"options": "Packing Type",
			"insert_after": "custom_packing_details",
			"module": "Sukha",
		},
		{
			"fieldname": "custom_standard_packing",
			"label": "Standard Packing",
			"fieldtype": "Link",
			"options": "Standard Packing",
			"insert_after": "custom_packing_type",
			"module": "Sukha",
		},
		{
			"fieldname": "custom_packing_column_break",
			"fieldtype": "Column Break",
			"insert_after": "custom_standard_packing",
			"module": "Sukha",
		},
		{
			"fieldname": "custom_cost_sheet",
			"label": "Cost Sheet",
			"fieldtype": "Link",
			"options": "Cost Sheet",
			"insert_after": "custom_packing_column_break",
			"read_only": 1,
			"module": "Sukha",
		},
		_with(
			"custom_blanket_order_item",
			_ref("PI Item Reference", "custom_cost_sheet", "Proforma Invoice (Blanket Order) row this line came from."),
		),
	]


def get_custom_fields():
	return {
		"Blanket Order Item": [
			_with(
				"custom_quotation_item",
				_ref("Quotation Item Reference", "custom_cost_sheet", "Quotation row this PI line came from."),
			),
		],
		"Sales Order Item": [
			_with(
				"custom_blanket_order_item",
				_ref("PI Item Reference", "custom_cost_sheet", "Proforma Invoice (Blanket Order) row this line orders against."),
			),
			# chemical.api.cal_rate_qty treats quantity as a number
			{"fieldname": "quantity", "label": "Quantity", "fieldtype": "Float", "insert_after": "project", "hidden": 1, "module": "Sukha"},
			# Values are computed per row in sukha.doc_events.sales_order.set_row_packing_values
			{
				"fieldname": "custom_standard_packing_size_kg",
				"label": "Standard Packing Size (Kg)",
				"fieldtype": "Float",
				"insert_after": "custom_column_break_dtmlt",
				"fetch_from": "",
				"read_only": 1,
				"module": "Sukha",
			},
			{
				"fieldname": "custom_qty_stuffed_in_one_fcl_kg",
				"label": "Qty Stuffed in one FCL (Kg)",
				"fieldtype": "Float",
				"insert_after": "custom_total_number_of_fcl",
				"fetch_from": "",
				"read_only": 1,
				"module": "Sukha",
			},
			{
				"fieldname": "custom_total_quantity_kg",
				"label": "Total Quantity (Kg)",
				"fieldtype": "Float",
				"insert_after": "custom_qty_stuffed_in_one_fcl_kg",
				"fetch_from": "",
				"read_only": 1,
				"module": "Sukha",
			},
			{
				"fieldname": "custom_no_of_packs",
				"label": "No. of Packs",
				"fieldtype": "Float",
				"insert_after": "custom_total_quantity_kg",
				"read_only": 1,
				"description": "Total Quantity (Kg) / Packing Unit Size (Kg) of this row. Not rounded.",
				"module": "Sukha",
			},
			# Was fetched from Cost Sheet total_weight_mt, a container total in MT, not a per-unit Kg weight.
			{
				"fieldname": "custom_gross_wtunit_kg",
				"label": "Gross Wt/Unit (Kg)",
				"fieldtype": "Float",
				"insert_after": "custom_no_of_packs",
				"fetch_from": "",
				"module": "Sukha",
			},
		],
		"Delivery Note Item": [
			{"fieldname": "quantity", "label": "Quantity", "fieldtype": "Float", "insert_after": "page_break", "hidden": 1, "module": "Sukha"},
			{"fieldname": "price", "label": "Price", "fieldtype": "Currency", "insert_after": "quantity", "hidden": 1, "module": "Sukha"},
			*[{**f, "insert_after": "price"} if f["fieldname"] == "custom_packing_details" else f for f in _packing_fields("Delivery Note Item")],
		],
		"Sales Invoice Item": [
			{"fieldname": "quantity", "label": "Quantity", "fieldtype": "Float", "insert_after": "page_break", "hidden": 1, "module": "Sukha"},
			{"fieldname": "price", "label": "Price", "fieldtype": "Currency", "insert_after": "quantity", "hidden": 1, "module": "Sukha"},
			*[{**f, "insert_after": "price"} if f["fieldname"] == "custom_packing_details" else f for f in _packing_fields("Sales Invoice Item")],
		],
	}


def execute():
	# Misspelled field; chemical.api.cal_rate_qty reads "quantity". It held no data when replaced.
	quanity = frappe.db.get_value("Custom Field", {"dt": "Sales Invoice Item", "fieldname": "quanity"})
	if quanity:
		if frappe.db.has_column("Sales Invoice Item", "quanity") and frappe.db.sql(
			"select 1 from `tabSales Invoice Item` where ifnull(quanity, 0) != 0 limit 1"
		):
			frappe.throw("Sales Invoice Item.quanity has data. Copy it to quantity before removing it.")
		frappe.delete_doc("Custom Field", quanity, ignore_permissions=True)

	# Sales Order Item.quantity was Data; refuse to convert non-numeric values silently.
	bad = frappe.db.sql(
		"""select count(*) from `tabSales Order Item`
		where ifnull(quantity, '') != '' and quantity not regexp '^-?[0-9]+([.][0-9]+)?$'"""
	)[0][0]
	if bad:
		frappe.throw(f"{bad} Sales Order Item rows have non-numeric quantity. Fix them before converting to Float.")
	# Custom Field validation allows neither Data -> Float nor Int -> Float.
	for fieldname in (
		"quantity",
		"custom_standard_packing_size_kg",
		"custom_qty_stuffed_in_one_fcl_kg",
		"custom_total_quantity_kg",
	):
		convert_to_float("Sales Order Item", fieldname)

	create_custom_fields(get_custom_fields(), update=True)
	frappe.clear_cache()



def convert_to_float(dt, fieldname):
	"""Change a Data/Int custom field to Float by updating the record and the column directly."""
	name = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": fieldname})
	if not name or frappe.db.get_value("Custom Field", name, "fieldtype") == "Float":
		return
	if frappe.db.get_value("Custom Field", name, "fieldtype") == "Data":
		frappe.db.sql(f"update `tab{dt}` set `{fieldname}` = null where trim(ifnull(`{fieldname}`, '')) = ''")
	frappe.db.sql("update `tabCustom Field` set fieldtype = 'Float' where name = %s", name)
	frappe.clear_cache(doctype=dt)
	frappe.db.updatedb(dt)

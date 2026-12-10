"""Row-level quantity accounting for Selling Blanket Orders (Proforma Invoices).

A PI can repeat an Item Code (different packing, rate or Cost Sheet), so ordered and
remaining quantities are tracked per Blanket Order Item row through
Sales Order Item.custom_blanket_order_item, never by Item Code alone.
"""

from collections import Counter, defaultdict

import frappe
from frappe import _
from frappe.utils import flt

from erpnext.manufacturing.doctype.blanket_order import blanket_order as bo_module

# Standard implementation, kept for Purchase Orders.
standard_validate_against_blanket_order = bo_module.validate_against_blanket_order


def get_bo_rows(bo_name, lock=False):
	return frappe.db.sql(
		f"""select name, idx, item_code, qty
		from `tabBlanket Order Item`
		where parent = %s and parenttype = 'Blanket Order'
		order by idx
		{"for update" if lock else ""}""",
		bo_name,
		as_dict=True,
	)


def get_row_ordered_qty(bo_name, bo_rows, exclude_order=None, lock=False):
	"""Return {Blanket Order Item name: ordered stock qty} from submitted Sales Orders.

	Sales Order rows saved before the row reference existed carry only the Item Code.
	Their qty goes to the only PI row with that Item Code. If the Item Code is repeated
	(possible only for rows added later through Update Items), it fills rows in idx order.
	"""
	conditions = ""
	values = {"bo": bo_name}
	if exclude_order:
		conditions = "and so.name != %(exclude)s"
		values["exclude"] = exclude_order

	so_rows = frappe.db.sql(
		f"""select soi.custom_blanket_order_item as row_ref, soi.item_code, soi.stock_qty
		from `tabSales Order Item` soi
		inner join `tabSales Order` so on so.name = soi.parent
		where soi.blanket_order = %(bo)s
			and so.docstatus = 1
			and so.status not in ('Stopped', 'Closed')
			{conditions}
		{"for update" if lock else ""}""",
		values,
		as_dict=True,
	)

	row_names = {r.name for r in bo_rows}
	ordered = defaultdict(float)
	legacy = defaultdict(float)
	for d in so_rows:
		if d.row_ref and d.row_ref in row_names:
			ordered[d.row_ref] += flt(d.stock_qty)
		else:
			legacy[d.item_code] += flt(d.stock_qty)

	for item_code, qty in legacy.items():
		rows = [r for r in bo_rows if r.item_code == item_code]
		for i, r in enumerate(rows):
			if qty <= 0:
				break
			is_last = i == len(rows) - 1
			take = qty if is_last else min(qty, max(flt(r.qty) - ordered[r.name], 0))
			ordered[r.name] += take
			qty -= take

	return ordered


def validate_against_blanket_order(order_doc):
	"""Replacement for erpnext...blanket_order.validate_against_blanket_order on Sales Order.

	Each SO row is checked against the PI row it references. Several SO rows using the
	same PI row are added together. PI rows are locked so two simultaneous submissions
	cannot both use the same remaining quantity.
	"""
	if order_doc.doctype != "Sales Order":
		return standard_validate_against_blanket_order(order_doc)

	rows = [d for d in order_doc.get("items") if d.against_blanket_order and d.blanket_order]
	if not rows:
		return

	allowance = flt(frappe.db.get_single_value("Selling Settings", "blanket_order_allowance"))
	by_bo = defaultdict(list)
	for d in rows:
		by_bo[d.blanket_order].append(d)

	for bo_name in sorted(by_bo):
		bo = frappe.db.get_value(
			"Blanket Order", bo_name, ["docstatus", "blanket_order_type", "customer"], as_dict=True
		)
		if not bo:
			frappe.throw(_("Blanket Order {0} does not exist.").format(bo_name))
		if bo.docstatus != 1:
			frappe.throw(_("Blanket Order {0} must be submitted.").format(bo_name))
		if bo.blanket_order_type != "Selling":
			frappe.throw(_("Blanket Order {0} is not a Selling Blanket Order.").format(bo_name))
		if bo.customer and order_doc.customer and bo.customer != order_doc.customer:
			frappe.throw(
				_("Blanket Order {0} belongs to customer {1}, not {2}.").format(
					bo_name, bo.customer, order_doc.customer
				)
			)

		bo_rows = get_bo_rows(bo_name, lock=True)
		by_name = {r.name: r for r in bo_rows}
		code_count = Counter(r.item_code for r in bo_rows)

		requested = defaultdict(float)
		so_rows_for = defaultdict(list)
		for d in by_bo[bo_name]:
			ref = d.get("custom_blanket_order_item")
			if not ref:
				if code_count[d.item_code] == 1:
					ref = next(r.name for r in bo_rows if r.item_code == d.item_code)
					d.custom_blanket_order_item = ref
				elif code_count[d.item_code] == 0:
					frappe.throw(
						_("Row #{0}: Item {1} is not in Blanket Order {2}.").format(d.idx, d.item_code, bo_name)
					)
				else:
					frappe.throw(
						_(
							"Row #{0}: Item {1} appears more than once in Blanket Order {2}. "
							"Remove this row and add it again from the Blanket Order so the PI row is linked."
						).format(d.idx, d.item_code, bo_name)
					)

			src = by_name.get(ref)
			if not src:
				frappe.throw(
					_("Row #{0}: PI row reference {1} does not belong to Blanket Order {2}.").format(
						d.idx, ref, bo_name
					)
				)
			if src.item_code != d.item_code:
				frappe.throw(
					_("Row #{0}: Item {1} does not match Item {2} on Blanket Order {3} row {4}.").format(
						d.idx, d.item_code, src.item_code, bo_name, src.idx
					)
				)

			requested[ref] += flt(d.stock_qty) or flt(d.qty) * flt(d.conversion_factor or 1)
			so_rows_for[ref].append(str(d.idx))

		ordered = get_row_ordered_qty(bo_name, bo_rows, exclude_order=order_doc.name, lock=True)
		precision = frappe.get_precision("Blanket Order Item", "qty") or 3

		for ref, qty in requested.items():
			src = by_name[ref]
			if not flt(src.qty):
				continue
			remaining = flt(src.qty) - ordered.get(ref, 0)
			allowed = remaining + (remaining * (allowance / 100))
			if flt(qty, precision) > flt(allowed, precision):
				frappe.throw(
					_(
						"Row(s) {0}: Item {1} cannot be ordered more than {2} against Blanket Order {3} row {4}."
					).format(
						", ".join(so_rows_for[ref]), src.item_code, flt(allowed, precision), bo_name, src.idx
					)
				)

"""Keep chemical's quantity/price fields in step with qty/rate on Sukha sales documents.

chemical.api.cal_rate_qty (before_validate on Delivery Note / Sales Invoice) sets
qty = quantity and rate = price. Sukha items do not use as-is concentration, and the
quantity/price fields are hidden, so qty and rate are what users and mappers change.
Without this, a return (qty negated by ERPNext, quantity still positive) fails with
"Stock Qty must be negative", and a server-side qty change is silently reverted.
Sukha's hooks run before chemical's (installed-app order), so chemical sees synced values.
"""

import frappe
from frappe.utils import flt


def before_validate(doc, method=None):
	for d in doc.get("items") or []:
		if not d.get("item_code") or d.get("concentration"):
			continue
		if frappe.get_cached_value("Item", d.item_code, "maintain_as_is_stock") not in (None, "", "0", 0):
			continue
		if d.meta.has_field("quantity"):
			d.quantity = flt(d.qty)
		if d.meta.has_field("price") and d.get("price"):
			d.price = flt(d.rate)

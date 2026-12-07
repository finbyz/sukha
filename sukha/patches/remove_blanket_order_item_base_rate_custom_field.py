import frappe


def execute():
	# ERPNext v16 now ships base_rate as a standard field in Blanket Order Item.
	# Drop the old Sukha custom field record so fixture sync does not clash.
	# Deleting a Custom Field record keeps the DB column and its data.
	name = "Blanket Order Item-base_rate"
	if frappe.db.exists("Custom Field", name):
		frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)

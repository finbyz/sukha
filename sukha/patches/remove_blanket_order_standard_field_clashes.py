import frappe

# ERPNext v16 now ships these as standard fields in Blanket Order, with the same
# fieldnames. Drop the old Sukha custom field records so fixture sync does not clash.
# Deleting a Custom Field record keeps the DB column and its data.
CUSTOM_FIELDS = (
	"Blanket Order-custom_currency",  # currency
	"Blanket Order-custom_exchange_rate",  # conversion_rate
	"Blanket Order-custom_price_list",  # selling_price_list
	"Blanket Order-custom_price_list_currency",  # price_list_currency
	"Blanket Order-custom_price_list_exchange_rate",  # plc_conversion_rate
)


def execute():
	for name in CUSTOM_FIELDS:
		if frappe.db.exists("Custom Field", name):
			frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)

from erpnext.selling.doctype.sales_order import sales_order as so_module
from erpnext.selling.doctype.sales_order.sales_order import SalesOrder

from sukha.blanket_order_rows import validate_against_blanket_order

# SalesOrder.validate calls the name imported into its own module, so replace it there.
# Purchase Order keeps the standard function.
so_module.validate_against_blanket_order = validate_against_blanket_order


class CustomSalesOrder(SalesOrder):
	pass

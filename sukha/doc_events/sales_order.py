import frappe
from frappe.utils import flt
from sukha.address_sync import validate_sales_order_addresses

def before_insert(self,method):
    if self.items and self.items[0].blanket_order:
        cs = frappe.get_doc("Blanket Order", self.items[0].blanket_order)
        self.selling_price_list = frappe.db.get_value("Quotation",cs.custom_quotation,"selling_price_list")
        self.price_list_currency = frappe.db.get_value("Quotation",cs.custom_quotation,"price_list_currency")
        self.plc_conversion_rate = frappe.db.get_value("Quotation",cs.custom_quotation,"plc_conversion_rate")

def validate(self, method):
    validate_sales_order_addresses(self)

    # Update Sales Order header fields from first item's Cost Sheet
    if self.items and self.items[0].custom_cost_sheet:
        cs = frappe.get_doc("Cost Sheet", self.items[0].custom_cost_sheet)
        
        field_map = {
            "custom_container_type": "container_type",
            "payment_terms_template": "customer_payment_terms",
            # "shipping_terms": "incoterm",
            "incoterm": "incoterm",
            "port_of_loading": "port_of_loading",
            "port_of_discharge": "port_of_discharge",
            "country_of_destination": "country_of_destination",
            # "pre_carriage_by": "loading_location",
            "custom_std_pakcing": "custom_std_pakcing",
            "custom_number_of_containers":"total_fcl"
        }
        
        for so_field, cs_field in field_map.items():
            value = cs.get(cs_field)
            if value is not None:
                self.set(so_field, value)
    
    set_row_packing_values(self)


# Kg per stock UOM. Other UOMs are left blank rather than guessed.
KG_PER_UOM = {"MT": 1000, "Kg": 1, "KG": 1, "Kgs": 1}


def set_row_packing_values(self):
    """Packing figures for each row from its own Cost Sheet and its own quantity.

    Cost Sheet total_quantity / total_weight_mt are MT for the whole costing, so they are
    not used as this row's Kg quantity. Pack counts are not rounded.
    """
    for row in self.items:
        if not row.custom_cost_sheet:
            continue
        cs = frappe.db.get_value(
            "Cost Sheet",
            row.custom_cost_sheet,
            ["total_fcl", "packing_unit_size", "units_per_fcl"],
            as_dict=True,
        )
        if not cs:
            continue
        unit_kg = flt(cs.packing_unit_size)
        row.custom_total_number_of_fcl = cs.total_fcl
        row.custom_standard_packing_size_kg = unit_kg
        row.custom_qty_stuffed_in_one_fcl_kg = flt(cs.units_per_fcl) * unit_kg

        factor = KG_PER_UOM.get(row.stock_uom)
        stock_qty = flt(row.stock_qty) or flt(row.qty) * flt(row.conversion_factor or 1)
        row.custom_total_quantity_kg = stock_qty * factor if factor else 0
        row.custom_no_of_packs = (
            flt(row.custom_total_quantity_kg / unit_kg, 3) if factor and unit_kg else 0
        )
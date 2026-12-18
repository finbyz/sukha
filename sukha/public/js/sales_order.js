frappe.ui.form.on("Sales Order", {
    // Buyer and Shipping text on Sales Order are filled by ERPNext's own handlers.
    custom_notify_address_name(frm) {
        update_so_notify_address_display(frm);
    },
    refresh: function(frm) {
        if (!frm.doc.customer) return;

        frappe.db.get_value(
            "Customer",
            frm.doc.customer,
            [
                "custom_customer_profile_type",
                "custom_specific_customer_category"
            ]
        ).then(r => {
            let profile_type = r.message.custom_customer_profile_type;
            let category = r.message.custom_specific_customer_category;

            console.log(profile_type);
            console.log(category);

            // Only apply logic when Profile Type is "Domestic / Merchant"
            if (profile_type === "Domestic / Merchant") {

                if (category === "Domestic") {
                    frm.set_df_property("custom_freight_charges", "hidden", 1);
                    frm.set_df_property("custom_container_requirement", "hidden", 1);
                    frm.set_df_property("custom_docuements", "hidden", 1);
                    // frm.set_df_property("custom_section_break_4ukfq", "reqd", 1);

                }
                else if (category === "Merchant") {
                    frm.set_df_property("custom_freight_charges", "hidden", 1);
                    frm.set_df_property("custom_container_requirement", "hidden", 0);
                    frm.set_df_property("custom_docuements", "hidden", 1);
                    // frm.set_df_property("custom_section_break_4ukfq", "reqd", 1);

                        
                }

            } else {
                // Export or any other profile type
                frm.set_df_property("custom_freight_charges", "hidden", 0);
                frm.set_df_property("custom_container_requirement", "hidden", 0);
                frm.set_df_property("custom_docuements", "hidden", 0);
                // frm.set_df_property("custom_section_break_4ukfq", "reqd", 0);
            }

            frm.refresh_fields([
                "custom_freight_charges",
                "custom_container_requirement"
            ]);
        });
    }
});

// Fill the Notify formatted address from its own selected Address (never from
// customer_address), for immediate feedback. The server sync on save is
// authoritative. A response is applied only if the link still holds the Address
// that started the request, so a slow earlier response cannot overwrite a later
// choice or a clear.
function update_so_notify_address_display(frm) {
    if (frm.doc.docstatus !== 0) return;

    const address = frm.doc.custom_notify_address_name;
    if (!address) {
        if (frm.doc.custom_notify_company_address) frm.set_value("custom_notify_company_address", "");
        return;
    }

    frappe
        .call({
            method: "frappe.contacts.doctype.address.address.get_address_display",
            args: { address_dict: address },
        })
        .then((r) => {
            if (frm.doc.custom_notify_address_name !== address) return;
            frm.set_value("custom_notify_company_address", r.message || "");
        });
}

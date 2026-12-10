erpnext.accounts.taxes.setup_tax_validations("Blanket Order");
erpnext.accounts.taxes.setup_tax_filters("Sales Taxes and Charges");

frappe.ui.form.on("Blanket Order", {
    tax_category(frm) {
        select_blanket_order_taxes(frm);
    },
    taxes_and_charges(frm) {
        if (!frm.doc.taxes_and_charges) {
            frm.set_value("taxes", []);
            queue_blanket_tax_calculation(frm);
            return;
        }
        const template = frm.doc.taxes_and_charges;
        frappe.call({
            method: "erpnext.controllers.accounts_controller.get_taxes_and_charges",
            args: {
                master_doctype: "Sales Taxes and Charges Template",
                master_name: template,
            },
            callback(r) {
                if (!r.exc && frm.doc.taxes_and_charges === template) {
                    frm.set_value("taxes", r.message || []).then(() => queue_blanket_tax_calculation(frm));
                }
            },
        });
    },
    taxes_add(frm) {
        queue_blanket_tax_calculation(frm);
    },
    taxes_remove(frm) {
        queue_blanket_tax_calculation(frm);
    },
    customer(frm) {
        if (!frm.doc.taxes_and_charges) select_blanket_order_taxes(frm);
    },
	customer_address(frm) {
		update_address_display(frm, "customer_address", "address");
	},
	shipping_address_name(frm) {
		update_address_display(frm, "shipping_address_name", "custom_shipping_address");
	},
	notify_address_name(frm) {
		update_address_display(frm, "notify_address_name", "notify_company_address");
	},
	setup: function (frm) {
        frm.cscript.tax_table = "Sales Taxes and Charges";
		if (frm.custom_make_buttons) {
			delete frm.custom_make_buttons["Sales Order"];
		}
	},
	refresh: function (frm) {
        frm.set_query("taxes_and_charges", () => ({
            filters: { company: frm.doc.company, disabled: 0 },
        }));
        if (frm.doc.__islocal && frm.doc.blanket_order_type === "Selling") {
            queue_blanket_tax_calculation(frm);
        }
		if (frm.doc.__islocal) {
            if (!frm.doc.currency) {
                frm.set_value('currency', frappe.defaults.get_user_default('currency'));
            }
            if (!frm.doc.conversion_rate) {
                frm.set_value('conversion_rate', 1.0);
            }
        }
		set_customer_address_query(frm);
		set_shipping_address_name_query(frm);
		set_notify_address_name_query(frm);
		setTimeout(function () {
			frm.remove_custom_button("Sales Order", "Create");
			if (frm.doc.customer && frm.doc.docstatus === 1 && frm.doc.to_date > frappe.datetime.get_today()) {
				frm.add_custom_button(
					__("Sales Order"),
					function () {
						erpnext.blanket_order_custom.show_item_selection_dialog(frm, "Sales Order");
					},
					__("Create")
				);
			}
		}, 0);
	},
	currency: function(frm) {
        if (frm.doc.currency && frm.doc.company) {
            const company_currency = frappe.get_doc(':Company', frm.doc.company).default_currency;
            if (frm.doc.currency !== company_currency) {
                frm.call({
                    method: 'erpnext.setup.utils.get_exchange_rate',
                    args: {
                        from_currency: frm.doc.currency,
                        to_currency: company_currency,
                        transaction_date: frm.doc.transaction_date || frappe.datetime.get_today()
                    },
                    callback: function(r) {
                        if (r.message) {
                            frm.set_value('conversion_rate', r.message);
                            calculate_base_rate(frm);
                        }
                    }
                });
            } else {
                frm.set_value('conversion_rate', 1.0);
                calculate_base_rate(frm);
            }
        }
    },
	conversion_rate: function(frm) {
        calculate_base_rate(frm);
        queue_blanket_tax_calculation(frm);
    },
	transaction_date: function(frm) {
        if (frm.doc.currency && frm.doc.company) {
            const company_currency = frappe.get_doc(':Company', frm.doc.company).default_currency;
            if (frm.doc.currency !== company_currency) {
                frm.trigger('currency');
            }
        }
    },
	company: function(frm) {
        if (frm.doc.__islocal || frm.doc.currency) {
            frm.trigger('currency');
        }
        if (!frm.doc.taxes_and_charges) select_blanket_order_taxes(frm);
    }
});

// Fill a formatted address field from its selected Address, for immediate feedback.
// The server sync on save is authoritative. The formatted HTML is kept as is so
// address lines, Phone and Email stay on separate lines in the Text Editor field.
// A response is applied only if the link still holds the Address that started the
// request, so a slow earlier response cannot overwrite a later choice or a clear.
function update_address_display(frm, link_field, display_field) {
	if (frm.doc.docstatus !== 0) return;

	const address = frm.doc[link_field];
	if (!address) {
		if (frm.doc[display_field]) frm.set_value(display_field, "");
		return;
	}

	frappe
		.call({
			method: "frappe.contacts.doctype.address.address.get_address_display",
			args: { address_dict: address },
		})
		.then((r) => {
			if (frm.doc[link_field] !== address) return;
			frm.set_value(display_field, r.message || "");
		});
}

frappe.ui.form.on('Blanket Order Item', {
    rate: function(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (frm.doc.conversion_rate && row.rate) {
            const base_rate = flt(row.rate) * flt(frm.doc.conversion_rate);
            frappe.model.set_value(cdt, cdn, 'base_rate', base_rate);
            frappe.model.set_value(cdt, cdn, 'base_amount', base_rate * flt(row.qty));
        }
        frappe.model.set_value(cdt, cdn, 'amount', flt(row.rate) * flt(row.qty));
        queue_blanket_tax_calculation(frm);
    },

    qty: function(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (frm.doc.conversion_rate && row.rate) {
            const base_rate = flt(row.rate) * flt(frm.doc.conversion_rate);
            frappe.model.set_value(cdt, cdn, 'base_rate', base_rate);
            frappe.model.set_value(cdt, cdn, 'base_amount', base_rate * flt(row.qty));
        }
        frappe.model.set_value(cdt, cdn, 'amount', flt(row.rate) * flt(row.qty));
        queue_blanket_tax_calculation(frm);
    }
});

function calculate_base_rate(frm) {
    if (!frm.doc.conversion_rate || !frm.doc.items) return;

    frm.doc.items.forEach(function(item) {
        if (item.rate) {
            const base_rate = flt(item.rate) * flt(frm.doc.conversion_rate);
            const base_amount = base_rate * flt(item.qty);
            const amount = flt(item.rate) * flt(item.qty);
            
            frappe.model.set_value(item.doctype, item.name, 'base_rate', base_rate);
            frappe.model.set_value(item.doctype, item.name, 'base_amount', base_amount);
            frappe.model.set_value(item.doctype, item.name, 'amount', amount);
        }
    });

    frm.refresh_field('items');
    queue_blanket_tax_calculation(frm);
}


function select_blanket_order_taxes(frm) {
    if (frm.doc.blanket_order_type !== "Selling" || !frm.doc.company || !frm.doc.customer) return;
    const company = frm.doc.company;
    const customer = frm.doc.customer;
    const tax_category = frm.doc.tax_category;
    frappe.call({
        method: "erpnext.accounts.party.set_taxes",
        args: {
            party: customer,
            party_type: "Customer",
            posting_date: frm.doc.order_date || frm.doc.from_date || frappe.datetime.get_today(),
            company: company,
            tax_category: tax_category,
            billing_address: frm.doc.customer_address,
            shipping_address: frm.doc.shipping_address_name,
        },
        callback(r) {
            if (!r.exc && r.message && frm.doc.company === company &&
                frm.doc.customer === customer && frm.doc.tax_category === tax_category &&
                r.message !== frm.doc.taxes_and_charges) {
                frm.set_value("taxes_and_charges", r.message);
            }
        },
    });
}

function queue_blanket_tax_calculation(frm) {
    if (frm.doc.blanket_order_type !== "Selling") return;
    clearTimeout(frm._blanket_tax_timer);
    const request_id = (frm._blanket_tax_request_id || 0) + 1;
    frm._blanket_tax_request_id = request_id;
    frm._blanket_tax_timer = setTimeout(() => {
        if (!frm.doc.company || !frm.doc.currency || !frm.doc.conversion_rate) return;
        frappe.call({
            method: "sukha.override.blanket_order.preview_blanket_order_taxes",
            args: { doc: frm.doc },
            callback(r) {
                if (r.exc || !r.message || request_id !== frm._blanket_tax_request_id) return;
                (frm.doc.taxes || []).forEach((row, index) => {
                    const amounts = r.message.taxes[index] || {};
                    Object.assign(row, amounts);
                });
                frm.refresh_field("taxes");
                frm.set_value({
                    total_taxes_and_charges: r.message.total_taxes_and_charges,
                    base_total_taxes_and_charges: r.message.base_total_taxes_and_charges,
                });
            },
        });
    }, 200);
}

frappe.ui.form.on("Sales Taxes and Charges", {
    charge_type: queue_blanket_tax_calculation,
    account_head: queue_blanket_tax_calculation,
    rate: queue_blanket_tax_calculation,
    tax_amount: queue_blanket_tax_calculation,
    row_id: queue_blanket_tax_calculation,
    included_in_print_rate: queue_blanket_tax_calculation,
});

erpnext.blanket_order_custom = erpnext.blanket_order_custom || {};

erpnext.blanket_order_custom.show_item_selection_dialog = function (frm, target_doctype) {
	let countries = [
		...new Set(
			(frm.doc.items || [])
				.map((i) => i.custom_final_country_of_destination)
				.filter((v) => !!v)
		),
	];

	let dialog = new frappe.ui.Dialog({
		title: __("Select Items for {0}", [target_doctype]),
		size: "large",
		fields: [
			{
				fieldtype: "Select",
				fieldname: "country_filter",
				label: __("Final Country of Destination"),
				reqd: 0,
				options: [""].concat(countries),
				onchange: function () {
					erpnext.blanket_order_custom.render_item_table(
						dialog,
						frm,
						dialog.get_value("country_filter")
					);
				},
			},
			{
				fieldtype: "HTML",
				fieldname: "items_html",
			},
		],
		primary_action_label: __("Create"),
		primary_action: function () {
	let selected = dialog.selected_items || [];

	if (!selected.length) {
		frappe.msgprint(__("Please select at least one item"));
		return;
	}

	dialog.hide();

	erpnext.blanket_order_custom.create_order(
		frm,
		target_doctype,
		selected,
		dialog.get_value("country_filter")
	);
},
	});

	dialog.selected_items = [];
	erpnext.blanket_order_custom.render_item_table(dialog, frm, "");
	dialog.show();
};

erpnext.blanket_order_custom.render_item_table = function (dialog, frm, country_filter) {
	let items = (frm.doc.items || []).filter(
		(i) => !country_filter || i.custom_final_country_of_destination === country_filter
	);

	let rows = items
		.map((item) => {
			let checked = dialog.selected_items.includes(item.name) ? "checked" : "";
			return `
				<tr>
					<td style="text-align:center;">
						<input type="checkbox" class="item-select-checkbox" data-name="${item.name}" ${checked}>
					</td>
					<td style="text-align:center;">${item.idx}</td>
					<td>${frappe.utils.escape_html(item.item_code || "")}<br><span class="text-muted">${frappe.utils.escape_html(item.item_name || "")}</span></td>
					<td>${frappe.utils.escape_html(item.custom_packing_type || "")}${item.custom_standard_packing ? `<br><span class="text-muted">${frappe.utils.escape_html(item.custom_standard_packing)}</span>` : ""}</td>
					<td>${frappe.utils.escape_html(item.custom_final_country_of_destination || "")}</td>
					<td style="text-align:right;">${format_currency(item.rate, frm.doc.currency)}</td>
					<td style="text-align:right;">${item.qty}</td>
					<td style="text-align:right;">${item.ordered_qty || 0}</td>
					<td style="text-align:right;">${flt(item.qty) - flt(item.ordered_qty)}</td>
				</tr>
			`;
		})
		.join("");

	let html = `
		<div style="max-height: 320px; overflow-y: auto; margin-top: 10px;">
		<table class="table table-bordered">
			<thead>
				<tr>
					<th style="width:40px;"><input type="checkbox" id="select-all-items"></th>
					<th>${__("Row")}</th>
					<th>${__("Item")}</th>
					<th>${__("Packing")}</th>
					<th>${__("Destination")}</th>
					<th>${__("Rate")}</th>
					<th>${__("Qty")}</th>
					<th>${__("Ordered Qty")}</th>
					<th>${__("Remaining")}</th>
				</tr>
			</thead>
			<tbody>
				${rows || `<tr><td colspan="9" style="text-align:center;">${__("No items found")}</td></tr>`}
			</tbody>
		</table>
		</div>
	`;

	let $wrapper = dialog.fields_dict.items_html.$wrapper;
	$wrapper.html(html);

	$wrapper.find(".item-select-checkbox").on("change", function () {
		let name = $(this).attr("data-name");
		if ($(this).is(":checked")) {
			if (!dialog.selected_items.includes(name)) dialog.selected_items.push(name);
		} else {
			dialog.selected_items = dialog.selected_items.filter((n) => n !== name);
		}
	});

	$wrapper.find("#select-all-items").on("change", function () {
		let checked = $(this).is(":checked");
		$wrapper.find(".item-select-checkbox").prop("checked", checked).trigger("change");
	});
};

erpnext.blanket_order_custom.create_order = function (
	frm,
	target_doctype,
	selected_items,
	country
) {
	frappe.call({
		method: "sukha.override.blanket_order.make_order",
		args: {
			source_name: frm.doc.name,
			target_doctype: target_doctype,
			selected_items: selected_items,
			country: country,
		},
		freeze: true,
		freeze_message: __("Creating {0}...", [target_doctype]),
		callback: function (r) {
			if (r.message) {
				frappe.model.sync(r.message);
				frappe.set_route("Form", r.message.doctype, r.message.name);
			}
		},
	});
};

function set_shipping_address_name_query(frm) {
	frm.set_query("shipping_address_name", () => {
		return {
			query: "frappe.contacts.doctype.address.address.address_query",
			filters: {
				link_doctype: "Customer",
				link_name: frm.doc.customer
			}
		};
	});
}
function set_customer_address_query(frm) {
	frm.set_query("customer_address", () => {
		return {
			query: "frappe.contacts.doctype.address.address.address_query",
			filters: {
				link_doctype: "Customer",
				link_name: frm.doc.customer
			}
		};
	});
}
function set_notify_address_name_query(frm) {
	frm.set_query("notify_address_name", () => {
		return {
			query: "frappe.contacts.doctype.address.address.address_query",
			filters: {
				link_doctype: "Customer",
				link_name: frm.doc.customer
			}
		};
	});
}

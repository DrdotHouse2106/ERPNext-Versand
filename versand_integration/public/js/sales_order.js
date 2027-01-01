// »Dropshipper verschickt«: Lieferschein nur mit den Artikeln des gewählten Lieferanten.
frappe.ui.form.on("Sales Order", {
	async refresh(frm) {
		if (frm.doc.docstatus !== 1 || frm.doc.per_delivered >= 100 || ["Closed", "On Hold"].includes(frm.doc.status)) return;
		const name = frm.doc.name;
		const options = await frappe.xcall("versand_integration.dropship.get_options", { sales_order: name });
		if (!options.length || frm.doc.name !== name) return;
		frm.add_custom_button(__("Dropshipper verschickt"), () => dropship_dialog(frm, options), __("Create"));
	},
});

function dropship_dialog(frm, options) {
	const unpaid = frm.doc.shopware_order_id && frm.doc.shopware_payment_status !== "Paid";
	const html = (supplier) => {
		const o = options.find((x) => x.supplier === supplier) || options[0];
		return `<ul>${o.items.map((i) => `<li>${frappe.utils.escape_html(i)}</li>`).join("")}</ul>`;
	};
	const d = new frappe.ui.Dialog({
		title: __("Dropshipper verschickt"),
		fields: [
			{
				fieldname: "supplier", label: __("Dropshipper"), fieldtype: "Select", reqd: 1, default: options[0].supplier,
				options: options.map((o) => ({ value: o.supplier, label: o.name })),
				onchange: () => d.get_field("items").$wrapper.html(html(d.get_value("supplier"))),
			},
			{ fieldname: "items", fieldtype: "HTML", options: html(options[0].supplier) },
			{ fieldname: "allow_unpaid", fieldtype: "Check", label: __("Auch ohne Zahlungseingang verschicken"), hidden: unpaid ? 0 : 1 },
			{ fieldname: "hint", fieldtype: "HTML", options: `<p class="text-muted small">${__("Bucht den Lieferschein. Danach Etikett kaufen und an den Dropshipper senden. Artikel aus dem eigenen Lager bleiben offen.")}</p>` },
		],
		primary_action_label: __("Lieferschein buchen"),
		async primary_action(v) {
			d.hide();
			const dn = await frappe.xcall("versand_integration.dropship.create_delivery_note", {
				sales_order: frm.doc.name, supplier: v.supplier, allow_unpaid: v.allow_unpaid || 0,
			});
			frappe.set_route("Form", "Delivery Note", dn);
		},
	});
	d.show();
}

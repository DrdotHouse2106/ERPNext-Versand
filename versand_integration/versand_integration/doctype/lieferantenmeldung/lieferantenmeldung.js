frappe.ui.form.on("Lieferantenmeldung", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.status !== "Offen") return;
		if (["Funktionswunsch", "Abrechnung"].includes(frm.doc.art)) {
			frm.add_custom_button(__("Erledigt"), () => frm.set_value("status", "Übernommen").then(() => frm.save()));
		} else {
			frm.add_custom_button(__("Übernehmen"), () => uebernehmen(frm)).addClass("btn-primary");
		}
		frm.add_custom_button(__("Ablehnen"), () => frm.set_value("status", "Abgelehnt").then(() => frm.save()));
	},
});

async function uebernehmen(frm) {
	if (frm.is_dirty()) await frm.save();
	const run = (args) => frm.call("uebernehmen", args).then(() => { frappe.show_alert({ message: __("Übernommen"), indicator: "green" }); frm.reload_doc(); });
	if (frm.doc.art === "EK-Änderung") {
		frappe.confirm(__("EK von {0} ab {1} auf {2} setzen?", [frm.doc.item, frappe.datetime.str_to_user(frm.doc.gueltig_ab), format_currency(frm.doc.neuer_ek, "EUR")]), () => run({}));
		return;
	}
	frappe.prompt(
		[
			{ fieldname: "item_code", fieldtype: "Data", label: __("Artikelnummer"), reqd: 1 },
			{ fieldname: "item_group", fieldtype: "Link", options: "Item Group", label: __("Artikelgruppe"), reqd: 1 },
		],
		run, __("Artikel anlegen"), __("Anlegen")
	);
}

frappe.ui.form.on("Statement Line Map", {
	setup(frm) {
		frm.set_query("account", "items", () => ({ filters: { company: frm.doc.company } }));
	},
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Re-run Auto-map"), () => {
			frappe.confirm(__("Re-classify all automatically mapped accounts? Rows you edited by hand are kept."), () => {
				frm.call("refresh_auto_map").then(() => frm.reload_doc());
			});
		});
		frm.set_intro(__("Each account is assigned to a statement line used by Ledger Pulse and the Financial Health Lab. " +
			"Change a row to override it; edited rows are never overwritten by auto-map."), "blue");
	},
});
frappe.ui.form.on("Statement Line Map Item", {
	line_code(frm, cdt, cdn) {
		frappe.model.set_value(cdt, cdn, "auto_mapped", 0);
	},
});

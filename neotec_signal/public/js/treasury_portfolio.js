frappe.ui.form.on("Treasury Portfolio", {
	setup(frm) {
		["investment_account", "bank_account", "income_account", "gain_loss_account", "fees_account"].forEach((f) => {
			frm.set_query(f, () => ({ filters: { company: frm.doc.company, is_group: 0 } }));
		});
	},
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Take Snapshot"), () => {
			frm.call("take_snapshot").then((r) => {
				frappe.show_alert({ message: __("Snapshot {0} ready", [r.message]), indicator: "green" });
				frm.reload_doc();
			});
		}, __("Neotec Signal"));
		frm.add_custom_button(__("Plan Cash Raise"), () => {
			frappe.new_doc("Liquidity Plan", { portfolio: frm.doc.name });
		}, __("Neotec Signal"));
		frm.add_custom_button(__("New Transaction"), () => {
			frappe.new_doc("Treasury Transaction", { portfolio: frm.doc.name });
		}, __("Neotec Signal"));
		if (frm.doc.last_snapshot) {
			frm.add_custom_button(__("Open Snapshot"), () => frappe.set_route("Form", "Portfolio Snapshot", frm.doc.last_snapshot));
		}
	},
});

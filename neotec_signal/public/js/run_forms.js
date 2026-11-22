// Shared buttons for Financial Health Run, Cash Forecast Run and Liquidity Plan
// Loaded once per form type; the guard stops handlers being registered twice.
if (!window.__neotec_signal_run_forms) {
window.__neotec_signal_run_forms = true;
["Financial Health Run", "Cash Forecast Run", "Liquidity Plan"].forEach((dt) => {
	frappe.ui.form.on(dt, {
		refresh(frm) {
			if (frm.is_new()) return;
			frm.add_custom_button(__("Run Again"), () => {
				frm.call("rerun").then(() => frm.reload_doc());
			});
			if (frm.doc.status === "Failed" && frm.doc.error) {
				frm.set_intro(frappe.utils.escape_html(frm.doc.error), "red");
			} else if (frm.doc.status === "Completed") {
				const lang = (frappe.boot.lang || "en").startsWith("ar");
				const text = lang ? (frm.doc.narrative_ar || frm.doc.narrative) : frm.doc.narrative;
				if (text) frm.set_intro(frappe.utils.escape_html(text), "green");
			}
			frm.add_custom_button(__("Signal Cockpit"), () => frappe.set_route("signal-cockpit"));
		},
	});
});
}

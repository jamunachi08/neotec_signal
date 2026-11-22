frappe.ui.form.on("Signal Instrument", {
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.instrument_type === "Equity") {
			frm.add_custom_button(__("Run Sharia Screen"), () => {
				frm.call("run_sharia_screen").then((r) => {
					const res = r.message || {};
					const rows = (res.checks || []).map((c) =>
						`<tr><td>${__(c.check)}</td><td>${c.value == null ? "-" : c.value.toFixed(2) + "%"}</td>` +
						`<td>${c.limit == null ? "-" : c.limit + "%"}</td><td>${c.ok ? "✔" : "✖"}</td></tr>`).join("");
					frappe.msgprint({
						title: __("Screening result: {0}", [__(res.status)]),
						message: `<table class="table table-bordered"><tr><th>${__("Check")}</th><th>${__("Value")}</th>` +
							`<th>${__("Limit")}</th><th></th></tr>${rows}</table>` +
							`<p class="text-muted">${__("Screening aid only. The ruling belongs to the company's Sharia adviser.")}</p>`,
					});
					frm.reload_doc();
				});
			}, __("Neotec Signal"));
		}
		frm.add_custom_button(__("Prices"), () => frappe.set_route("List", "Signal Price", { instrument: frm.doc.name }));
	},
});

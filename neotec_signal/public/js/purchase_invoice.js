// Neotec Signal: supplier e-invoice QR check on Purchase Invoice
frappe.ui.form.on("Purchase Invoice", {
	refresh(frm) {
		if (frm.doc.signal_supplier_qr && !frm.is_new()) {
			frm.add_custom_button(__("Check Supplier QR"), () => {
				frappe.call({
					method: "neotec_signal.api.check_purchase_invoice_qr",
					args: { name: frm.doc.name },
					freeze: true,
				}).then((r) => {
					const res = r.message || {};
					frappe.msgprint({
						title: __("Supplier QR: {0}", [__(res.status)]),
						indicator: res.status === "Verified" ? "green" : "red",
						message: `<pre style="white-space:pre-wrap">${frappe.utils.escape_html(res.detail || "")}</pre>`,
					});
					frm.reload_doc();
				});
			}, __("Neotec Signal"));
		}
		const st = frm.doc.signal_qr_status;
		if (st && st !== "Not checked") {
			frm.dashboard.add_indicator(__("Supplier QR: {0}", [__(st)]), st === "Verified" ? "green" : "red");
		}
	},
});

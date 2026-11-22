"""Supplier e-invoice QR check on Purchase Invoice."""

from __future__ import annotations

import frappe
from frappe import _

from neotec_signal.engines import zatca_qr


def check(doc) -> dict:
	text = (doc.get("signal_supplier_qr") or "").strip()
	if not text:
		return {"status": "Not checked", "checks": [], "detail": ""}
	try:
		fields = zatca_qr.decode(text)
	except zatca_qr.QRError as exc:
		return {"status": "Invalid", "checks": [], "detail": str(exc)}
	vat = frappe.db.get_value("Supplier", doc.supplier, "tax_id") if doc.get("supplier") else None
	checks = zatca_qr.verify(fields, {
		"vat_number": vat,
		"total": doc.get("grand_total"),
		"vat_total": doc.get("total_taxes_and_charges"),
		"posting_date": str(doc.get("bill_date") or doc.get("posting_date") or ""),
	})
	failed = [c for c in checks if not c["ok"]]
	lines = [f"{'OK' if c['ok'] else 'FAIL'} - {c['detail']}" for c in checks]
	lines.insert(0, f"Seller: {fields.get('seller_name')} | Phase {fields.get('phase')} QR | {fields.get('timestamp')}")
	return {"status": "Mismatch" if failed else "Verified", "checks": checks, "detail": "\n".join(lines), "fields": fields}


def on_validate(doc, method=None):
	if not doc.get("signal_supplier_qr"):
		if doc.get("signal_qr_status") not in (None, "", "Not checked"):
			doc.signal_qr_status = "Not checked"
			doc.signal_qr_detail = ""
		return
	if not frappe.db.get_single_value("Signal Settings", "qr_check_on_save"):
		return
	res = check(doc)
	doc.signal_qr_status = res["status"]
	doc.signal_qr_detail = res["detail"]


def before_submit(doc, method=None):
	if not frappe.db.get_single_value("Signal Settings", "qr_block_submit"):
		return
	if doc.get("signal_supplier_qr") and doc.get("signal_qr_status") in ("Mismatch", "Invalid"):
		frappe.throw(_("Supplier QR check failed ({0}). Correct the invoice or the QR text before submitting.\n{1}")
			.format(doc.signal_qr_status, doc.signal_qr_detail or ""), title=_("Supplier e-Invoice QR"))

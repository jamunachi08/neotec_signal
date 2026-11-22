"""Decode and check the QR code printed on Saudi (ZATCA) tax invoices.

The QR payload is base64 of a TLV byte string. Tags 1-5 are mandatory on all
e-invoices: 1 seller name, 2 seller VAT number, 3 timestamp, 4 invoice total
(with VAT), 5 VAT total. Phase 2 adds 6 invoice hash, 7 ECDSA signature,
8 public key and, for simplified invoices, 9 certificate signature.

This module verifies the *content* of a supplier's QR against the purchase
invoice recorded in ERPNext. It does not verify the cryptographic signature.
"""

from __future__ import annotations

import base64
import binascii

TAG_NAMES = {1: "seller_name", 2: "vat_number", 3: "timestamp", 4: "total", 5: "vat_total",
	6: "invoice_hash", 7: "signature", 8: "public_key", 9: "certificate_signature"}
TEXT_TAGS = {1, 2, 3, 4, 5, 6}


class QRError(ValueError):
	pass


def _read_length(buf: bytes, i: int) -> tuple[int, int]:
	first = buf[i]
	if first < 0x80:
		return first, i + 1
	count = first & 0x7F
	if count == 0 or count > 2 or i + 1 + count > len(buf):
		raise QRError("Invalid TLV length")
	return int.from_bytes(buf[i + 1:i + 1 + count], "big"), i + 1 + count


def decode(payload: str) -> dict:
	try:
		raw = base64.b64decode(payload.strip(), validate=True)
	except (binascii.Error, ValueError) as exc:
		raise QRError("QR text is not valid base64") from exc
	i, fields = 0, {}
	while i < len(raw):
		if i + 2 > len(raw):
			raise QRError("Truncated TLV")
		tag = raw[i]
		length, i = _read_length(raw, i + 1)
		value = raw[i:i + length]
		if len(value) != length:
			raise QRError("Truncated TLV value")
		i += length
		name = TAG_NAMES.get(tag, f"tag_{tag}")
		fields[name] = value.decode("utf-8") if tag in TEXT_TAGS else base64.b64encode(value).decode()
	for t in (1, 2, 3, 4, 5):
		if TAG_NAMES[t] not in fields:
			raise QRError(f"Mandatory QR field missing: {TAG_NAMES[t]}")
	fields["phase"] = 2 if "signature" in fields else 1
	return fields


def encode(seller_name: str, vat_number: str, timestamp: str, total, vat_total) -> str:
	"""Build a phase-1 style payload (tags 1-5). Used for tests and samples."""
	out = b""
	for tag, val in enumerate([seller_name, vat_number, timestamp, str(total), str(vat_total)], start=1):
		b = val.encode("utf-8")
		out += bytes([tag, len(b)]) + b
	return base64.b64encode(out).decode()


def valid_vat_number(vat: str) -> bool:
	"""Saudi VAT registration numbers are 15 digits starting and ending with 3."""
	v = (vat or "").strip()
	return len(v) == 15 and v.isdigit() and v[0] == "3" and v[-1] == "3"


def verify(fields: dict, expected: dict, tolerance: float = 0.01) -> list[dict]:
	"""Compare decoded QR fields with the ERP document.

	expected: {vat_number, total, vat_total, posting_date (ISO, optional)}.
	Returns a list of checks {check, ok, detail}."""
	checks = []

	def add(name, ok, detail):
		checks.append({"check": name, "ok": bool(ok), "detail": detail})

	add("vat_format", valid_vat_number(fields.get("vat_number")),
		f"Seller VAT number in QR: {fields.get('vat_number')}")
	if expected.get("vat_number"):
		add("vat_matches_supplier", fields.get("vat_number") == str(expected["vat_number"]).strip(),
			f"QR {fields.get('vat_number')} vs supplier {expected['vat_number']}")
	for key, label in (("total", "Invoice total"), ("vat_total", "VAT total")):
		if expected.get(key) is not None:
			try:
				qr_val = float(fields.get(key))
			except (TypeError, ValueError):
				add(f"{key}_matches", False, f"{label}: QR value is not a number")
				continue
			ok = abs(qr_val - float(expected[key])) <= tolerance
			add(f"{key}_matches", ok, f"{label}: QR {qr_val:.2f} vs invoice {float(expected[key]):.2f}")
	if expected.get("posting_date") and fields.get("timestamp"):
		qr_date = fields["timestamp"][:10]
		add("date_plausible", qr_date <= str(expected["posting_date"])[:10],
			f"QR date {qr_date} vs posting date {str(expected['posting_date'])[:10]}")
	return checks

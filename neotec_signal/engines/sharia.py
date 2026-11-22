"""Sharia screening aid for listed equities.

Financial-ratio screens commonly used by GCC Sharia boards compare a company's
interest-bearing debt, interest-bearing cash/securities and non-permissible
income against thresholds. Thresholds and the denominator (market
capitalisation or total assets) differ between standards, so both are
configurable. Defaults below are typical values only.

This is a screening aid for the treasury team. The final ruling belongs to the
company's Sharia adviser or board.
"""

from __future__ import annotations

DEFAULTS = {
	"max_debt_pct": 30.0,
	"max_interest_cash_pct": 30.0,
	"max_impermissible_income_pct": 5.0,
}


def screen(data: dict, thresholds: dict | None = None) -> dict:
	"""data: {business_permissible (bool), denominator, interest_bearing_debt,
	interest_bearing_cash, impermissible_income, total_income}."""
	t = {**DEFAULTS, **(thresholds or {})}
	den = float(data.get("denominator") or 0)
	checks = []

	def pct(a, b):
		return 100.0 * float(a or 0) / float(b) if b else None

	business_ok = bool(data.get("business_permissible", True))
	checks.append({"check": "business_activity", "value": None, "limit": None, "ok": business_ok})
	for key, field, limit_key in (("debt", "interest_bearing_debt", "max_debt_pct"),
			("interest_cash", "interest_bearing_cash", "max_interest_cash_pct")):
		v = pct(data.get(field), den)
		checks.append({"check": key, "value": v, "limit": t[limit_key], "ok": v is not None and v <= t[limit_key]})
	inc = pct(data.get("impermissible_income"), data.get("total_income"))
	checks.append({"check": "impermissible_income", "value": inc, "limit": t["max_impermissible_income_pct"],
		"ok": inc is not None and inc <= t["max_impermissible_income_pct"]})
	missing = [c["check"] for c in checks if c["value"] is None and c["check"] != "business_activity"]
	status = "Not screened" if missing else ("Compliant" if all(c["ok"] for c in checks) else "Non-compliant")
	purification = None
	if inc is not None and data.get("dividend") is not None:
		purification = float(data["dividend"]) * inc / 100.0
	return {"status": status, "checks": checks, "missing": missing, "purification_amount": purification}

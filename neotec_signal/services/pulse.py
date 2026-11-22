"""Ledger Pulse: compute and store the daily score for a company."""

from __future__ import annotations

import frappe
from frappe.utils import getdate, today

from neotec_signal.engines import narrative, turbulence
from neotec_signal.engines.statements import LINE_CODES
from neotec_signal.services import ai, registry
from neotec_signal.services.statements import movement_matrix


def _label(code: str) -> str:
	return LINE_CODES.get(code, (code, code))[0]


def _label_ar(code: str) -> str:
	return LINE_CODES.get(code, (code, code))[1]


def compute(company: str, as_of=None, store: bool = True) -> dict:
	s = frappe.get_cached_doc("Signal Settings")
	gran = s.pulse_granularity or "Daily"
	window, min_obs = int(s.pulse_window or 120), int(s.pulse_min_obs or 30)
	keys, labels, matrix = movement_matrix(company, as_of or today(), window + 1, gran)
	result = {"company": company, "granularity": gran, "series": [], "latest": None}
	if not labels or len(matrix) <= min_obs:
		result["message"] = f"Not enough history: {len(matrix)} periods with postings, {min_obs} needed."
		return result
	series = turbulence.pulse_series(matrix, labels, window=window, min_obs=min_obs)
	result["series"] = [{"date": k, "score": p["score"] if p else None} for k, p in zip(keys, series)]
	last = series[-1]
	if not last:
		return result
	lvl = turbulence.level(last["score"], float(s.pulse_warn or 85), float(s.pulse_alert or 95))
	drivers_en = [{**d, "group": _label(d["group"]), "code": d["group"]} for d in last["drivers"]]
	drivers_ar = [{**d, "group": _label_ar(d["group"])} for d in last["drivers"]]
	en = narrative.pulse_text(last["score"], lvl, drivers_en, "en")
	ar = narrative.pulse_text(last["score"], lvl, drivers_ar, "ar")
	result["latest"] = {"date": keys[-1], "score": last["score"], "level": lvl, "distance": last["distance"],
		"drivers": drivers_en, "narrative": en, "narrative_ar": ar}
	if store:
		_store(company, gran, result["latest"])
	return result


def _store(company, gran, latest):
	facts = {"score": latest["score"], "level": latest["level"],
		"drivers": [{"line": d["group"], "direction": d["direction"], "share_pct": round(d["share"] * 100, 1),
			"movement": round(d["movement"], 2), "typical": round(d["typical"], 2)} for d in latest["drivers"]]}
	en, ar = ai.both(facts, latest["narrative"], latest["narrative_ar"])
	name = frappe.db.get_value("Pulse Score", {"company": company, "pulse_date": latest["date"]})
	doc = frappe.get_doc("Pulse Score", name) if name else frappe.new_doc("Pulse Score")
	doc.update({"company": company, "pulse_date": getdate(latest["date"]), "granularity": gran,
		"score": latest["score"], "level": latest["level"], "distance": latest["distance"],
		"narrative": en, "narrative_ar": ar})
	doc.set("drivers", [{"line_code": d["group"], "share": d["share"] * 100, "direction": d["direction"],
		"movement": d["movement"], "typical": d["typical"]} for d in latest["drivers"]])
	doc.flags.ignore_permissions = True
	doc.save()
	if latest["level"] == "turbulent":
		_notify(company, doc)
	return doc


def _notify(company, doc):
	role = frappe.db.get_single_value("Signal Settings", "pulse_notify_role")
	if not role:
		return
	users = frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent")
	for user in set(users):
		if user in ("Administrator", "Guest"):
			continue
		frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert",
			"document_type": "Pulse Score", "document_name": doc.name,
			"subject": f"Ledger Pulse {doc.score:.0f}/100 for {company}: turbulent",
			"email_content": doc.narrative}).insert(ignore_permissions=True)


def run_all(as_of=None):
	for company in frappe.get_all("Statement Line Map", pluck="company"):
		with registry.run_logged("LEDGER_PULSE", company):
			compute(company, as_of)

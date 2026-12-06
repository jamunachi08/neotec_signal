"""Financial Health Lab: statements -> ratios -> scores -> narrative."""

from __future__ import annotations

import json

import frappe

from neotec_signal.engines import narrative, ratios, scores
from neotec_signal.engines.statements import derive
from neotec_signal.services import ai, registry
from neotec_signal.services.statements import period_statement, periods


def run(doc) -> None:
	"""Populate a Financial Health Run document in place (caller saves)."""
	with registry.run_logged("FIN_HEALTH", doc.company, lambda: ("Financial Health Run", doc.name)):
		count = max(2, int(doc.periods or 3))
		plist = periods(doc.company, doc.period_type, count, doc.to_date)
		if len(plist) < 1:
			frappe.throw("No periods found. Check the Fiscal Year setup for this company.")
		derived, prev = [], None
		for p in plist:
			raw = period_statement(doc.company, p["from"], p["to"])
			cur = derive(raw, prev)
			derived.append((p, cur))
			prev = cur

		doc.set("ratios", [])
		for i, (p, cur) in enumerate(derived):
			prv = derived[i - 1][1] if i else None
			for r in ratios.compute_all(cur, prv):
				if r["value"] is None:
					continue
				doc.append("ratios", {"period_label": p["label"], "category": r["category"], "ratio_code": r["code"],
					"ratio_label": r["label"], "unit": r["unit"], "value": r["value"],
					"higher_is_better": 1 if r["higher_is_better"] else 0})

		cur = derived[-1][1]
		prv = derived[-2][1] if len(derived) > 1 else None
		alt = scores.altman_z2(cur)
		pio = scores.piotroski(cur, prv) if prv else {"score": None, "signals": []}
		ben = scores.beneish(cur, prv) if prv else {"score": None, "flag": None, "indices": {}}
		dup = scores.dupont(cur, prv)
		spr, zmi, gro = scores.springate(cur), scores.zmijewski(cur), scores.grover(cur)
		consensus = scores.distress_consensus(alt, spr, zmi, gro)
		wacc = (frappe.db.get_single_value("Signal Settings", "wacc_rate") or 0) / 100
		ev = scores.eva(cur, prv, wacc) if wacc else {"eva": None}
		grade = scores.health_grade(alt, pio, ben)

		doc.grade = grade
		doc.altman_z = alt["score"]
		doc.altman_zone = alt["zone"]
		doc.piotroski_score = pio["score"]
		doc.beneish_score = ben["score"]
		doc.beneish_flag = 1 if ben.get("flag") else 0
		doc.dupont_roe = (dup["roe"] or 0) * 100 if dup["roe"] is not None else None
		doc.cfo_estimated = 1 if cur.get("cfo_estimated") else 0
		doc.springate_score = spr.get("score")
		doc.zmijewski_probability = zmi["probability"] * 100 if zmi.get("probability") is not None else None
		doc.grover_score = gro.get("score")
		doc.distress_signals = f"{consensus['signals']} of {consensus['models']}"
		doc.wacc_used = wacc * 100 if wacc else None
		doc.roic_value = ev["roic"] * 100 if ev.get("roic") is not None else None
		doc.eva_spread = ev["spread"] * 100 if ev.get("spread") is not None else None
		doc.eva_amount = ev.get("eva")
		doc.statements_json = json.dumps([{"period": p["label"], "from": str(p["from"]), "to": str(p["to"]), "lines": s}
			for p, s in derived], indent=1, default=str)
		doc.scores_json = json.dumps({"altman": alt, "piotroski": pio, "beneish": ben, "dupont": dup, "springate": spr,
			"zmijewski": zmi, "grover": gro, "distress_consensus": consensus, "eva": ev}, indent=1, default=str)

		en = narrative.health_text(grade, alt, pio, ben, "en") + " " + narrative.distress_eva_text(consensus, ev, "en")
		ar = narrative.health_text(grade, alt, pio, ben, "ar") + " " + narrative.distress_eva_text(consensus, ev, "ar")
		facts = {"grade": grade, "altman_z": round(alt["score"], 2) if alt["score"] is not None else None,
			"altman_zone": alt["zone"], "piotroski": pio["score"],
			"beneish": round(ben["score"], 2) if ben.get("score") is not None else None,
			"beneish_review_flag": ben.get("flag"), "beneish_threshold": -1.78,
			"failed_piotroski_signals": [s["detail"] for s in pio["signals"] if not s["passed"]],
			"distress_models_signalling": consensus["signals"], "distress_models": consensus["models"],
			"roic_pct": round(ev["roic"] * 100, 1) if ev.get("roic") is not None else None,
			"wacc_pct": round(wacc * 100, 1) if wacc else None,
			"eva": round(ev["eva"]) if ev.get("eva") is not None else None}
		doc.narrative, doc.narrative_ar = ai.both(facts, en, ar)
		doc.status = "Completed"
		doc.error = None


def latest(company: str):
	name = frappe.db.get_value("Financial Health Run", {"company": company, "status": "Completed"}, "name",
		order_by="creation desc")
	return frappe.get_doc("Financial Health Run", name) if name else None

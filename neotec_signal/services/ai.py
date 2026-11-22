"""Optional AI narration through any OpenAI-compatible endpoint.

The model only rewrites facts we already computed. Its text is accepted only if
every number in it appears in those facts (see engines.narrative); otherwise the
deterministic narrative is kept. No ERP data other than the facts is sent.
"""

from __future__ import annotations

import json

import frappe

from neotec_signal.engines.narrative import numbers_supported

SYSTEM = ("You are a finance analyst writing for a CFO. Rewrite the facts into two or three short, plain sentences. "
	"Use only numbers present in the facts. Do not add advice beyond what the facts state. "
	"Write in {lang}.")


def narrate(facts: dict, fallback: str, lang: str = "en") -> str:
	settings = frappe.get_cached_doc("Signal Settings")
	if not settings.ai_enabled or not settings.ai_base_url or not settings.ai_model:
		return fallback
	try:
		import requests
		key = settings.get_password("ai_api_key", raise_exception=False) or ""
		resp = requests.post(
			settings.ai_base_url.rstrip("/") + "/chat/completions",
			headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
			json={"model": settings.ai_model, "temperature": 0.2, "messages": [
				{"role": "system", "content": SYSTEM.format(lang="Arabic" if lang == "ar" else "English")},
				{"role": "user", "content": json.dumps(facts, default=str, ensure_ascii=False)},
			]},
			timeout=int(settings.ai_timeout or 30),
		)
		resp.raise_for_status()
		text = resp.json()["choices"][0]["message"]["content"].strip()
	except Exception:
		frappe.log_error(title="Neotec Signal: AI narration failed")
		return fallback
	ok, bad = numbers_supported(text, facts)
	if not ok:
		frappe.logger("neotec_signal").info(f"AI narrative rejected; unsupported numbers {bad}")
		return fallback
	return text


def both(facts: dict, fallback_en: str, fallback_ar: str) -> tuple[str, str]:
	lang = frappe.db.get_single_value("Signal Settings", "narrative_language") or "both"
	en = narrate(facts, fallback_en, "en") if lang in ("en", "both") else fallback_en
	ar = narrate(facts, fallback_ar, "ar") if lang in ("ar", "both") else fallback_ar
	return en, ar

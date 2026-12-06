"""Deterministic narratives and the number guard for AI text.

Rule: numbers come from engines, words may come from a language model. Any
AI-written text is accepted only if every number it contains can be found in
the facts it was given (within rounding). Otherwise the deterministic template
narrative is used instead.
"""

from __future__ import annotations

import re

_NUM = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
	out = []
	for m in _NUM.findall(text or ""):
		try:
			out.append(float(m.replace(",", "")))
		except ValueError:
			pass
	return out


def _fact_numbers(facts) -> list[float]:
	vals = []

	def walk(x):
		if isinstance(x, bool):
			return
		if isinstance(x, (int, float)):
			vals.append(float(x))
		elif isinstance(x, str):
			vals.extend(numbers_in(x))
		elif isinstance(x, dict):
			for v in x.values():
				walk(v)
		elif isinstance(x, (list, tuple)):
			for v in x:
				walk(v)
	walk(facts)
	return vals


def numbers_supported(text: str, facts, ignore_below: float = 10.0) -> tuple[bool, list[float]]:
	"""Every number >= ignore_below in `text` must match a fact number, either
	directly, as a percentage (x100), or after rounding to 0-2 decimals.
	Small integers (counts, list markers) are ignored."""
	known = _fact_numbers(facts)
	cands = set()
	for k in known:
		for v in (k, k * 100, k / 1000, k / 1_000_000):
			for nd in (0, 1, 2):
				cands.add(round(v, nd))
	bad = []
	for n in numbers_in(text):
		if abs(n) < ignore_below:
			continue
		if not any(abs(n - c) <= max(0.051, abs(c) * 0.001) for c in cands):
			bad.append(n)
	return (not bad), bad


def fmt_money(v, currency="SAR"):
	return f"{currency} {v:,.0f}" if v is not None else "n/a"


def fmt_pct(v, nd=1):
	return f"{v * 100:.{nd}f}%" if v is not None else "n/a"


def pulse_text(score, level, drivers, lang="en"):
	if score is None:
		return "Not enough history yet." if lang == "en" else "لا يوجد تاريخ كافٍ بعد."
	top = ", ".join(f"{d['group']} ({'up' if d['direction'] == 'up' else 'down'})" for d in drivers[:3]) or "—"
	if lang == "ar":
		lv = {"calm": "هادئ", "elevated": "مرتفع", "turbulent": "مضطرب"}.get(level, level)
		return f"مؤشر النبض {score:.0f} من 100 ({lv}). أكبر المساهمين: {top}."
	return f"Ledger Pulse is {score:.0f}/100 ({level}). Main drivers: {top}."


def health_text(grade, altman, piotroski, beneish, lang="en"):
	z = altman.get("score")
	parts_en = [f"Overall health grade {grade}."]
	parts_ar = [f"التقييم العام للصحة المالية: {grade}."]
	if z is not None:
		parts_en.append(f"Altman Z'' is {z:.2f} ({altman['zone']} zone).")
		parts_ar.append(f"مؤشر ألتمان Z'' يساوي {z:.2f} (منطقة {dict(safe='آمنة', grey='رمادية', distress='خطر').get(altman['zone'], altman['zone'])}).")
	if piotroski.get("score") is not None:
		parts_en.append(f"Piotroski F-score is {piotroski['score']}/9.")
		parts_ar.append(f"مؤشر بيوتروسكي {piotroski['score']} من 9.")
	if beneish.get("score") is not None:
		flag_en = "above the -1.78 review threshold — review revenue recognition, receivables and accruals" if beneish["flag"] else "below the review threshold"
		flag_ar = "أعلى من حد المراجعة (-1.78) — يُنصح بمراجعة الإيرادات والذمم والمستحقات" if beneish["flag"] else "أقل من حد المراجعة"
		parts_en.append(f"Beneish M-score is {beneish['score']:.2f}, {flag_en}.")
		parts_ar.append(f"مؤشر بينيش {beneish['score']:.2f}، {flag_ar}.")
	return " ".join(parts_ar if lang == "ar" else parts_en)


def cash_text(result, buffer, currency="SAR", lang="en"):
	worst = result.get("worst_week") or {}
	prob = result.get("overall_breach_prob", 0)
	if lang == "ar":
		return (f"أسوأ أسبوع متوقع هو الأسبوع {worst.get('week')} برصيد {fmt_money(worst.get('p10'), currency)} "
			f"(احتمال 10%). احتمال النزول تحت الحد الأدنى {fmt_money(buffer, currency)}: {prob * 100:.0f}%.")
	return (f"The weakest week is week {worst.get('week')}, where there is a 10% chance the balance is at or below "
		f"{fmt_money(worst.get('p10'), currency)}. Probability of breaching the {fmt_money(buffer, currency)} buffer "
		f"within the horizon: {prob * 100:.0f}%.")


def distress_eva_text(consensus, ev, lang="en"):
	n, m = consensus.get("signals", 0), consensus.get("models", 0)
	parts = []
	if lang == "ar":
		parts.append(f"{n} من أصل {m} من نماذج التعثر المحاسبية تشير إلى خطر.")
		if ev.get("eva") is not None:
			sign = "تضيف" if ev["eva"] >= 0 else "تستهلك"
			parts.append(f"العائد على رأس المال المستثمر {ev['roic'] * 100:.1f}% مقابل تكلفة رأس المال {ev['wacc'] * 100:.1f}%، "
				f"أي أن الشركة {sign} قيمة اقتصادية بمقدار {abs(ev['eva']):,.0f}.")
			if ev.get("low_capital_base"):
				parts.append("تنبيه: معظم رأس المال محتفظ به نقداً، لذا فإن العائد على رأس المال المستثمر غير معبّر.")
		return " ".join(parts)
	parts.append(f"{n} of {m} accounting distress models signal distress.")
	if ev.get("eva") is not None:
		verb = "creates" if ev["eva"] >= 0 else "destroys"
		parts.append(f"Return on invested capital is {ev['roic'] * 100:.1f}% against a {ev['wacc'] * 100:.1f}% cost of capital, "
			f"so the business {verb} {abs(ev['eva']):,.0f} of economic value.")
		if ev.get("low_capital_base"):
			parts.append("Caution: most capital is held as cash, so invested capital is small and ROIC is not meaningful.")
	return " ".join(parts)

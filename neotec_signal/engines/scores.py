"""Composite health scores on the company's own statements.

- Altman Z'' (1995 revision for private and non-manufacturing firms, uses book
  equity so no share price is needed):
      Z'' = 6.56 X1 + 3.26 X2 + 6.72 X3 + 1.05 X4
      X1 = working capital / total assets
      X2 = retained earnings / total assets
      X3 = EBIT / total assets
      X4 = book equity / total liabilities
  Zones: > 2.60 safe, 1.10 - 2.60 grey, < 1.10 distress.

- Piotroski F-score (0-9): profitability, leverage/liquidity and efficiency
  signals comparing this period with the previous one.

- Beneish M-score (8-variable): flags patterns typical of earnings
  manipulation. M > -1.78 = "high risk of manipulation" (the original paper's
  cut-off). Used here as an internal-audit red flag on the company's own books,
  never as an accusation.

- DuPont (3-step) decomposition of ROE.
"""

from __future__ import annotations


def _div(a, b):
	try:
		a, b = float(a), float(b)
	except (TypeError, ValueError):
		return None
	return None if b == 0 else a / b


def _f(s, k):
	return float(s.get(k) or 0)


def altman_z2(s: dict) -> dict:
	ta, tl = _f(s, "total_assets"), _f(s, "total_liabilities")
	if ta <= 0:
		return {"score": None, "zone": "n/a", "components": {}}
	x1 = _f(s, "working_capital") / ta
	x2 = _f(s, "retained_earnings") / ta
	x3 = _f(s, "ebit") / ta
	x4 = (_f(s, "equity") / tl) if tl > 0 else 0.0
	z = 6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * x4
	zone = "safe" if z > 2.6 else ("grey" if z >= 1.1 else "distress")
	return {"score": z, "zone": zone, "components": {"x1": x1, "x2": x2, "x3": x3, "x4": x4}}


def piotroski(cur: dict, prev: dict) -> dict:
	"""Return {score, signals: [{code, passed, detail}]}. Needs two periods."""
	if not prev:
		return {"score": None, "signals": []}
	roa = lambda s: _div(_f(s, "net_income"), _f(s, "total_assets")) or 0.0
	lev = lambda s: _div(_f(s, "long_term_debt"), _f(s, "total_assets")) or 0.0
	cr = lambda s: _div(_f(s, "current_assets"), _f(s, "current_liabilities")) or 0.0
	gm = lambda s: _div(_f(s, "gross_profit"), _f(s, "revenue")) or 0.0
	at = lambda s: _div(_f(s, "revenue"), _f(s, "total_assets")) or 0.0
	cfo = _f(cur, "cfo")
	cfo_ta = _div(cfo, _f(cur, "total_assets")) or 0.0
	signals = [
		("roa_positive", roa(cur) > 0, "Return on assets is positive"),
		("cfo_positive", cfo > 0, "Operating cash flow is positive"),
		("roa_improving", roa(cur) > roa(prev), "Return on assets improved"),
		("accruals", cfo_ta > roa(cur), "Cash flow exceeds accounting profit"),
		("leverage_down", lev(cur) <= lev(prev), "Long-term debt ratio did not rise"),
		("liquidity_up", cr(cur) > cr(prev), "Current ratio improved"),
		("no_new_equity", _f(cur, "share_capital") <= _f(prev, "share_capital"), "No new share capital issued"),
		("margin_up", gm(cur) > gm(prev), "Gross margin improved"),
		("turnover_up", at(cur) > at(prev), "Asset turnover improved"),
	]
	return {"score": sum(1 for s in signals if s[1]),
		"signals": [{"code": c, "passed": bool(ok), "detail": d} for c, ok, d in signals]}


def beneish(cur: dict, prev: dict) -> dict:
	"""8-variable M-score. Returns {score, flag, indices} or score None."""
	if not prev:
		return {"score": None, "flag": None, "indices": {}}
	sales, sales_p = _f(cur, "revenue"), _f(prev, "revenue")
	if sales <= 0 or sales_p <= 0:
		return {"score": None, "flag": None, "indices": {}}

	def safe(v, default=1.0):
		return default if v is None else v

	dsri = safe(_div(_f(cur, "receivables") / sales, _f(prev, "receivables") / sales_p) if _f(prev, "receivables") else None)
	gm_c = _f(cur, "gross_profit") / sales
	gm_p = _f(prev, "gross_profit") / sales_p
	gmi = safe(_div(gm_p, gm_c))

	def aq(s):
		ta = _f(s, "total_assets")
		return 1 - (_f(s, "current_assets") + _f(s, "ppe_net")) / ta if ta else None
	aqi = safe(_div(aq(cur), aq(prev)) if aq(prev) else None)
	sgi = sales / sales_p

	def dep_rate(s):
		d = _f(s, "depreciation")
		return _div(d, d + _f(s, "ppe_net"))
	depi = safe(_div(dep_rate(prev), dep_rate(cur)) if dep_rate(cur) else None)
	sgai = safe(_div(_f(cur, "sga") / sales, _f(prev, "sga") / sales_p) if _f(prev, "sga") else None)

	def lv(s):
		return _div(_f(s, "current_liabilities") + _f(s, "long_term_debt"), _f(s, "total_assets"))
	lvgi = safe(_div(lv(cur), lv(prev)) if lv(prev) else None)
	tata = safe(_div(_f(cur, "net_income") - _f(cur, "cfo"), _f(cur, "total_assets")), 0.0)

	m = (-4.84 + 0.92 * dsri + 0.528 * gmi + 0.404 * aqi + 0.892 * sgi + 0.115 * depi
		- 0.172 * sgai + 4.679 * tata - 0.327 * lvgi)
	return {"score": m, "flag": m > -1.78,
		"indices": {"dsri": dsri, "gmi": gmi, "aqi": aqi, "sgi": sgi, "depi": depi,
			"sgai": sgai, "tata": tata, "lvgi": lvgi}}


def dupont(cur: dict, prev: dict | None = None) -> dict:
	def avg(k):
		return (_f(cur, k) + _f(prev, k)) / 2 if prev else _f(cur, k)
	margin = _div(_f(cur, "net_income"), _f(cur, "revenue"))
	turnover = _div(_f(cur, "revenue"), avg("total_assets"))
	leverage = _div(avg("total_assets"), avg("equity")) if avg("equity") > 0 else None
	roe = margin * turnover * leverage if None not in (margin, turnover, leverage) else None
	return {"net_margin": margin, "asset_turnover": turnover, "equity_multiplier": leverage, "roe": roe}


def health_grade(altman: dict, pio: dict, ben: dict) -> str:
	"""One-letter grade combining the three models (A best, E worst)."""
	points = 0
	zone = altman.get("zone")
	points += {"safe": 2, "grey": 1}.get(zone, 0)
	if pio.get("score") is not None:
		points += 2 if pio["score"] >= 7 else (1 if pio["score"] >= 4 else 0)
	if ben.get("flag") is False:
		points += 1
	return "ABCDE"[max(0, min(4, 5 - points))]


# ---------------------------------------------------------------- more accounting-only distress models
def springate(s: dict) -> dict:
	"""Springate S-score (1978): S < 0.862 signals likely failure."""
	ta, cl = _f(s, "total_assets"), _f(s, "current_liabilities")
	if ta <= 0:
		return {"score": None, "distress": None}
	x1 = _f(s, "working_capital") / ta
	x2 = _f(s, "ebit") / ta
	x3 = _f(s, "ebt") / cl if cl > 0 else 0.0
	x4 = _f(s, "revenue") / ta
	score = 1.03 * x1 + 3.07 * x2 + 0.66 * x3 + 0.4 * x4
	return {"score": score, "distress": score < 0.862, "threshold": 0.862}


def zmijewski(s: dict) -> dict:
	"""Zmijewski (1984) probit: probability of distress = Phi(X); above 0.5 signals distress."""
	from statistics import NormalDist
	ta, cl = _f(s, "total_assets"), _f(s, "current_liabilities")
	if ta <= 0:
		return {"score": None, "probability": None, "distress": None}
	cr = _f(s, "current_assets") / cl if cl > 0 else 0.0
	x = -4.336 - 4.513 * _f(s, "net_income") / ta + 5.679 * _f(s, "total_liabilities") / ta - 0.004 * cr
	prob = NormalDist().cdf(x)
	return {"score": x, "probability": prob, "distress": prob > 0.5, "threshold": 0.5}


def grover(s: dict) -> dict:
	"""Grover G-score (2001): <= -0.02 distress, >= 0.01 healthy, between = caution."""
	ta = _f(s, "total_assets")
	if ta <= 0:
		return {"score": None, "distress": None}
	roa = _f(s, "net_income") / ta
	g = 1.65 * _f(s, "working_capital") / ta + 3.404 * _f(s, "ebit") / ta - 0.016 * roa + 0.057
	zone = "distress" if g <= -0.02 else ("healthy" if g >= 0.01 else "caution")
	return {"score": g, "distress": g <= -0.02, "zone": zone}


def distress_consensus(altman: dict, spring: dict, zmij: dict, grov: dict) -> dict:
	"""How many of the four accounting distress models signal distress."""
	votes = {
		"altman": altman.get("zone") == "distress" if altman.get("score") is not None else None,
		"springate": spring.get("distress"),
		"zmijewski": zmij.get("distress"),
		"grover": grov.get("distress"),
	}
	counted = [v for v in votes.values() if v is not None]
	return {"votes": votes, "signals": sum(1 for v in counted if v), "models": len(counted)}


# ---------------------------------------------------------------- economic value added
def eva(cur: dict, prev: dict | None, wacc: float) -> dict:
	"""Economic value added = NOPAT - WACC x invested capital.

	NOPAT = EBIT x (1 - effective tax/Zakat rate on profit before tax).
	Invested capital = debt + equity - cash, averaged with the prior period when
	available. `wacc` is a decimal (0.10 = 10%)."""
	ebt = _f(cur, "ebt")
	tax_rate = (_f(cur, "tax_expense") / ebt) if ebt > 0 else 0.0
	tax_rate = min(max(tax_rate, 0.0), 1.0)
	nopat = _f(cur, "ebit") * (1 - tax_rate)

	def ic(s):
		return _f(s, "total_debt") + _f(s, "equity") - _f(s, "cash")
	invested = (ic(cur) + ic(prev)) / 2 if prev else ic(cur)
	if invested <= 0 or wacc is None:
		return {"nopat": nopat, "invested_capital": invested, "roic": None, "wacc": wacc, "spread": None, "eva": None,
			"low_capital_base": invested <= 0}
	roic = nopat / invested
	# when most capital sits in cash, invested capital is tiny and ROIC explodes: flag it
	low_base = invested < 0.10 * _f(cur, "total_assets")
	return {"nopat": nopat, "invested_capital": invested, "roic": roic, "wacc": wacc,
		"spread": roic - wacc, "eva": nopat - wacc * invested, "low_capital_base": low_base}

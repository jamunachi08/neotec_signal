"""Deposits, murabaha placements and sukuk: accrual, maturity ladder, yield.

Profit is accrued on a simple (non-compounding) basis between start and
maturity, which matches how most murabaha and time-deposit confirmations are
quoted in the GCC. Day-count conventions supported: ACT/360, ACT/365, 30/360.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from .fifo import D

DAY_COUNTS = ("ACT/360", "ACT/365", "30/360")


def _to_date(value) -> date:
	if isinstance(value, date):
		return value
	return date.fromisoformat(str(value)[:10])


def year_fraction(start, end, basis: str = "ACT/360") -> Decimal:
	s, e = _to_date(start), _to_date(end)
	if e <= s:
		return Decimal(0)
	if basis == "30/360":
		d1 = min(s.day, 30)
		d2 = 30 if (e.day == 31 and d1 == 30) else e.day
		days = 360 * (e.year - s.year) + 30 * (e.month - s.month) + (d2 - d1)
		return Decimal(days) / Decimal(360)
	days = (e - s).days
	return Decimal(days) / Decimal(365 if basis == "ACT/365" else 360)


def accrued_profit(face, rate_pct, start, maturity, as_of, basis="ACT/360") -> Decimal:
	"""Profit earned from start to min(as_of, maturity)."""
	end = min(_to_date(as_of), _to_date(maturity))
	return D(face) * D(rate_pct) / Decimal(100) * year_fraction(start, end, basis)


def profit_at_maturity(face, rate_pct, start, maturity, basis="ACT/360") -> Decimal:
	return D(face) * D(rate_pct) / Decimal(100) * year_fraction(start, maturity, basis)


def maturity_ladder(placements: list[dict], as_of, buckets=(7, 30, 90, 180, 365)) -> list[dict]:
	"""Group placements by days to maturity.

	Each placement: {name, face, rate, start, maturity, basis}. Returns a list of
	buckets {label, upto_days, principal, profit, count}; the last bucket is
	"> N days". Matured placements fall in the first bucket."""
	as_of_d = _to_date(as_of)
	edges = list(buckets)
	out = []
	prev = None
	for edge in edges:
		out.append({"label": f"0-{edge} days" if prev is None else f"{prev + 1}-{edge} days",
			"upto_days": edge, "principal": Decimal(0), "profit": Decimal(0), "count": 0})
		prev = edge
	out.append({"label": f"> {edges[-1]} days", "upto_days": None,
		"principal": Decimal(0), "profit": Decimal(0), "count": 0})
	for p in placements:
		days = (_to_date(p["maturity"]) - as_of_d).days
		idx = next((i for i, e in enumerate(edges) if days <= e), len(edges))
		bucket = out[idx]
		bucket["principal"] += D(p["face"])
		bucket["profit"] += profit_at_maturity(p["face"], p["rate"], p["start"], p["maturity"], p.get("basis") or "ACT/360")
		bucket["count"] += 1
	return out


def weighted_average_rate(placements: list[dict]) -> Decimal:
	total = sum((D(p["face"]) for p in placements), Decimal(0))
	if not total:
		return Decimal(0)
	return sum((D(p["face"]) * D(p["rate"]) for p in placements), Decimal(0)) / total


# ---------------------------------------------------------------- duration, convexity, DV01, rate shocks
FREQ = {"Monthly": 12, "Quarterly": 4, "Semi-Annual": 2, "Annual": 1, "At Maturity": 0}


def _add_months(d: date, months: int) -> date:
	import calendar
	y, m = divmod(d.month - 1 + months, 12)
	y, m = d.year + y, m + 1
	return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def future_cash_flows(face, rate_pct, start, maturity, frequency: str, as_of, basis="ACT/360") -> list[tuple[float, float]]:
	"""Remaining cash flows as (years from as_of, amount) for one placement or sukuk.

	'At Maturity': principal plus simple profit for the whole tenor, paid at maturity.
	Periodic: profit each period (face x rate / m) and principal at maturity; the
	schedule is built backwards from maturity."""
	s, m_d, a = _to_date(start), _to_date(maturity), _to_date(as_of)
	if m_d <= a:
		return []
	m = FREQ.get(frequency or "At Maturity", 0)
	face, rate = float(face), float(rate_pct) / 100.0
	if m == 0:
		amount = face + float(profit_at_maturity(face, rate_pct, s, m_d, basis))
		return [((m_d - a).days / 365.0, amount)]
	step = 12 // m
	dates, d = [], m_d
	while d > a:
		dates.append(d)
		d = _add_months(d, -step)
	dates.sort()
	flows = [((d - a).days / 365.0, face * rate / m) for d in dates]
	t_last, cpn = flows[-1]
	flows[-1] = (t_last, cpn + face)
	return flows


def price_at_yield(flows, y: float, m: int = 1) -> float:
	"""Present value of flows at annual yield y compounded m times a year (m = 0: simple)."""
	if m == 0:
		return sum(cf / (1 + y * t) for t, cf in flows)
	return sum(cf / (1 + y / m) ** (m * t) for t, cf in flows)


def risk_measures(flows, y: float, m: int = 1) -> dict:
	"""Macaulay and modified duration, convexity and DV01 (value change for -1bp)."""
	if not flows:
		return {"price": 0.0, "macaulay": 0.0, "modified": 0.0, "convexity": 0.0, "dv01": 0.0}
	p = price_at_yield(flows, y, m)
	if p == 0:
		return {"price": 0.0, "macaulay": 0.0, "modified": 0.0, "convexity": 0.0, "dv01": 0.0}
	mac = sum(t * (cf / (1 + y * t) if m == 0 else cf / (1 + y / m) ** (m * t)) for t, cf in flows) / p
	h = 0.0001
	p_up, p_dn = price_at_yield(flows, y + h, m), price_at_yield(flows, y - h, m)
	modified = (p_dn - p_up) / (2 * h * p)
	convexity = (p_up + p_dn - 2 * p) / (p * h * h)
	return {"price": p, "macaulay": mac, "modified": modified, "convexity": convexity, "dv01": p_dn - p}


def shock_ladder(positions: list[dict], shifts_bp=(-200, -100, -50, 50, 100, 200)) -> list[dict]:
	"""Repricing of fixed-income positions under parallel yield shifts.

	positions: [{name, flows, yield, m, value}] where value is the current carrying
	value; the change applied is the full-revaluation percentage change of the flows."""
	out = []
	for bp in shifts_bp:
		total = 0.0
		for p in positions:
			base = price_at_yield(p["flows"], p["yield"], p["m"])
			if not base:
				continue
			shocked = price_at_yield(p["flows"], p["yield"] + bp / 10000.0, p["m"])
			total += float(p["value"]) * (shocked / base - 1)
		out.append({"shift_bp": bp, "value_change": total})
	return out

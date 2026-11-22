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

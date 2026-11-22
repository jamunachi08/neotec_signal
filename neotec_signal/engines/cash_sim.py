"""Cash Lab: Monte Carlo cash forecast from real payment behaviour.

Inputs
- opening balance
- open receivables: {party, due_date, amount}
- open payables:    {party, due_date, amount}
- each party's historical delay sample (days paid after due; negative = early)
- fixed items: {date, amount} (+ inflow / - outflow), e.g. payroll, rent, Zakat

Each simulation draws, for every open item, a delay from that party's own
history (falling back to the pooled history, then to zero) and places the cash
in the week it would land. Items landing beyond the horizon are ignored.
We report P10 / P50 / P90 of the closing balance per week and the probability
of falling below a buffer at any point up to that week.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np


def _d(v) -> date:
	return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def simulate(opening: float, start, weeks: int, receivables: list[dict], payables: list[dict],
		delays: dict, fixed_items: list[dict] | None = None, buffer: float = 0.0,
		n_sims: int = 2000, seed: int = 7, pay_suppliers_on_time: bool = False) -> dict:
	rng = np.random.default_rng(seed)
	start_d = _d(start)
	horizon_days = weeks * 7
	flows = np.zeros((n_sims, weeks))

	pooled_ar = np.array([d for k, v in delays.items() if k.startswith("C::") for d in v] or [0], dtype=float)
	pooled_ap = np.array([d for k, v in delays.items() if k.startswith("S::") for d in v] or [0], dtype=float)

	def place(items, sign, prefix, pooled, on_time=False):
		for it in items:
			amount = float(it["amount"])
			if amount == 0:
				continue
			due_offset = (_d(it["due_date"]) - start_d).days
			sample = np.array(delays.get(f"{prefix}::{it['party']}") or [], dtype=float)
			if on_time:
				draws = np.zeros(n_sims)
			else:
				src = sample if sample.size >= 3 else pooled
				draws = rng.choice(src, size=n_sims, replace=True)
			# overdue items cannot land before today
			land = np.maximum(due_offset + draws, 0)
			week = (land // 7).astype(int)
			mask = (land < horizon_days)
			rows = np.nonzero(mask)[0]
			np.add.at(flows, (rows, week[mask]), sign * amount)

	place(receivables, 1.0, "C", pooled_ar)
	place(payables, -1.0, "S", pooled_ap, on_time=pay_suppliers_on_time)
	for it in fixed_items or []:
		off = (_d(it["date"]) - start_d).days
		if 0 <= off < horizon_days:
			flows[:, off // 7] += float(it["amount"])

	balances = opening + np.cumsum(flows, axis=1)
	running_min = np.minimum.accumulate(balances, axis=1)
	result = []
	for w in range(weeks):
		col = balances[:, w]
		result.append({
			"week": w + 1,
			"week_start": (start_d + timedelta(days=7 * w)).isoformat(),
			"p10": float(np.percentile(col, 10)),
			"p50": float(np.percentile(col, 50)),
			"p90": float(np.percentile(col, 90)),
			"breach_prob": float(np.mean(running_min[:, w] < buffer)),
			"expected_in": float(np.mean(np.clip(flows[:, w], 0, None))),
			"expected_out": float(np.mean(np.clip(flows[:, w], None, 0))),
		})
	worst = min(result, key=lambda r: r["p10"]) if result else None
	return {"weeks": result, "overall_breach_prob": result[-1]["breach_prob"] if result else 0.0,
		"worst_week": worst, "n_sims": n_sims}


def collection_priority(receivables: list[dict], delays: dict, start) -> list[dict]:
	"""Rank open receivables by expected days late x amount (who to chase first)."""
	start_d = _d(start)
	out = []
	for it in receivables:
		sample = delays.get(f"C::{it['party']}") or []
		exp_delay = float(np.mean(sample)) if len(sample) >= 3 else None
		due_in = (_d(it["due_date"]) - start_d).days
		expected_land = due_in + (exp_delay or 0)
		out.append({**it, "expected_delay": exp_delay, "expected_days_to_cash": expected_land,
			"priority": float(it["amount"]) * max(expected_land, 1)})
	return sorted(out, key=lambda r: -r["priority"])

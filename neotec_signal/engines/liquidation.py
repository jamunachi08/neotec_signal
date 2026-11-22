"""Raising cash from investments at the lowest expected cost.

Two parts:

1. `optimal_schedule` — for one listed holding, the classic optimal-execution
   trade-off (Almgren & Chriss, 2000): selling fast costs market impact,
   selling slowly exposes the position to price risk. With linear temporary and
   permanent impact the optimal holdings path is

       x_j = X * sinh(kappa * (T - t_j)) / sinh(kappa * T)

   where kappa depends on volatility, impact and the risk-aversion lambda.
   Impact parameters are derived from the bid-ask spread and average daily
   volume using the standard rule of thumb: temporary impact eta = spread /
   (1% of ADV), permanent impact gamma = spread / (10% of ADV), fixed cost
   epsilon = half the spread.

2. `plan_cash_raise` — across all holdings, choose what to sell to raise a
   target amount within a horizon, preferring (a) placements that mature within
   the horizon, (b) the cheapest sources per unit of cash raised (impact plus
   tax on realised gains), subject to a maximum participation of ADV per day.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class ImpactParams:
	sigma: float      # daily price volatility in currency per share
	eta: float        # temporary impact
	gamma: float      # permanent impact
	epsilon: float    # fixed cost per share


def impact_from_market(price: float, daily_vol_pct: float, spread: float, adv: float) -> ImpactParams:
	"""Derive impact parameters from observable market data.

	price: current price; daily_vol_pct: daily return volatility (0.02 = 2%);
	spread: bid-ask spread in currency; adv: average daily volume in shares."""
	adv = max(adv, 1.0)
	return ImpactParams(
		sigma=price * daily_vol_pct,
		eta=spread / (0.01 * adv),
		gamma=spread / (0.10 * adv),
		epsilon=spread / 2.0,
	)


def optimal_schedule(shares: float, days: int, params: ImpactParams, risk_aversion: float = 1e-6, periods: int | None = None):
	"""Return dict with holdings path, trade list, expected cost and std-dev of cost.

	shares: quantity to sell; days: horizon T in trading days; periods: number of
	trading intervals N (default = days)."""
	n = max(1, int(periods or days))
	T = float(max(days, 1))
	tau = T / n
	X = float(shares)
	eta_t = params.eta - 0.5 * params.gamma * tau
	if eta_t <= 0:
		eta_t = params.eta
	k_tilde_sq = risk_aversion * params.sigma ** 2 / eta_t if eta_t else 0.0
	if k_tilde_sq <= 0:
		kappa = 0.0
	else:
		kappa = math.acosh(0.5 * k_tilde_sq * tau * tau + 1) / tau

	holdings = []
	for j in range(n + 1):
		t = j * tau
		if kappa < 1e-12:
			x = X * (1 - t / T)  # risk-neutral limit: straight line (TWAP)
		else:
			x = X * math.sinh(kappa * (T - t)) / math.sinh(kappa * T)
		holdings.append(x)
	holdings[-1] = 0.0
	trades = [holdings[j] - holdings[j + 1] for j in range(n)]

	expected = 0.5 * params.gamma * X * X + params.epsilon * sum(abs(q) for q in trades) \
		+ (eta_t / tau) * sum(q * q for q in trades)
	variance = params.sigma ** 2 * tau * sum(x * x for x in holdings[1:])
	return {
		"holdings": holdings,
		"trades": trades,
		"expected_cost": expected,
		"cost_std": math.sqrt(max(variance, 0.0)),
		"kappa": kappa,
		"tau": tau,
	}


def min_days_for_participation(shares: float, adv: float, max_participation: float = 0.2) -> int:
	if shares <= 0:
		return 0
	per_day = max(adv * max_participation, 1.0)
	return int(math.ceil(shares / per_day))


def plan_cash_raise(holdings: list[dict], target: float, horizon_days: int, tax_rate_on_gain: float = 0.0,
		max_participation: float = 0.2, risk_aversion: float = 1e-6) -> dict:
	"""Plan how to raise `target` cash within `horizon_days`.

	Each holding dict:
	  name, kind ('listed' | 'placement'), qty, price, avg_cost,
	  for listed: adv, spread, daily_vol_pct
	  for placement: maturity_days (days to maturity), break_cost_pct (early-break penalty on principal)
	Returns {lines: [...], raised, shortfall, total_cost}.
	"""
	candidates = []
	for h in holdings:
		qty, price = float(h.get("qty") or 0), float(h.get("price") or 0)
		if qty <= 0 or price <= 0:
			continue
		value = qty * price
		gain_per_unit = max(0.0, price - float(h.get("avg_cost") or 0))
		if h.get("kind") == "placement":
			md = h.get("maturity_days")
			if md is not None and md <= horizon_days:
				cost_pct, note, days = 0.0, "Matures within horizon", max(int(md), 0)
			else:
				cost_pct, note, days = float(h.get("break_cost_pct") or 0) / 100.0, "Early break", 1
			candidates.append({"name": h["name"], "kind": "placement", "max_value": value, "price": price,
				"cost_pct": cost_pct + tax_rate_on_gain * gain_per_unit / price, "days": days, "note": note,
				"qty": qty, "gain_per_unit": gain_per_unit})
			continue
		adv = float(h.get("adv") or 0)
		if adv <= 0:
			continue
		max_qty = min(qty, adv * max_participation * max(horizon_days, 1))
		params = impact_from_market(price, float(h.get("daily_vol_pct") or 0.02), float(h.get("spread") or price * 0.002), adv)
		sched = optimal_schedule(max_qty, max(horizon_days, 1), params, risk_aversion)
		impact_pct = sched["expected_cost"] / (max_qty * price) if max_qty else 0.0
		candidates.append({"name": h["name"], "kind": "listed", "max_value": max_qty * price, "price": price,
			"cost_pct": impact_pct + tax_rate_on_gain * gain_per_unit / price,
			"days": min_days_for_participation(max_qty, adv, max_participation),
			"note": "Sell over schedule" if max_qty >= qty else "Capped by daily volume", "qty": max_qty,
			"params": params, "gain_per_unit": gain_per_unit})

	# Cheapest first; free maturities naturally sort to the top.
	candidates.sort(key=lambda c: (c["cost_pct"], c["days"]))
	remaining, lines, total_cost = float(target), [], 0.0
	for c in candidates:
		if remaining <= 0:
			break
		take_value = min(remaining, c["max_value"])
		qty = take_value / c["price"]
		line = {"name": c["name"], "kind": c["kind"], "qty": qty, "value": take_value,
			"est_cost": take_value * c["cost_pct"], "cost_pct": c["cost_pct"], "days": c["days"], "note": c["note"]}
		if c["kind"] == "listed":
			sched = optimal_schedule(qty, max(1, min(horizon_days, max(c["days"], 1))), c["params"], risk_aversion)
			line["schedule"] = sched["trades"]
			# impact cost for the actual quantity, plus tax on the realised gain
			tax = tax_rate_on_gain * max(0.0, c.get("gain_per_unit", 0.0)) * qty
			line["impact_cost"] = sched["expected_cost"]
			line["tax_cost"] = tax
			line["est_cost"] = sched["expected_cost"] + tax
			line["cost_pct"] = line["est_cost"] / take_value if take_value else 0.0
		lines.append(line)
		total_cost += line["est_cost"]
		remaining -= take_value
	raised = float(target) - max(remaining, 0.0)
	return {"lines": lines, "raised": raised, "shortfall": max(remaining, 0.0), "total_cost": total_cost}

"""Portfolio valuation, time-weighted returns and risk statistics.

Conventions
- Returns are decimals (0.01 = 1%).
- Annualisation uses `periods_per_year` (252 trading days by default).
- Volatility uses the sample standard deviation (n - 1).
- Treasury portfolios hold no internal cash: buying is treated as a capital
  contribution and selling or maturity as a withdrawal, so daily returns are
  time-weighted and not distorted by flows.
"""

from __future__ import annotations

import math
from statistics import NormalDist

TRADING_DAYS = 252


def _clean(values):
	return [float(v) for v in values if v is not None and math.isfinite(float(v))]


def mean(values):
	v = _clean(values)
	return sum(v) / len(v) if v else 0.0


def stdev(values):
	v = _clean(values)
	if len(v) < 2:
		return 0.0
	m = sum(v) / len(v)
	return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def simple_returns(values):
	out = []
	for prev, cur in zip(values[:-1], values[1:]):
		out.append(cur / prev - 1 if prev else 0.0)
	return out


def annualised_volatility(returns, periods_per_year=TRADING_DAYS):
	return stdev(returns) * math.sqrt(periods_per_year)


def annualised_return(returns, periods_per_year=TRADING_DAYS):
	r = _clean(returns)
	if not r:
		return 0.0
	growth = 1.0
	for x in r:
		growth *= 1 + x
	if growth <= 0:
		return -1.0
	return growth ** (periods_per_year / len(r)) - 1


def cumulative_return(returns):
	growth = 1.0
	for x in _clean(returns):
		growth *= 1 + x
	return growth - 1


def sharpe_ratio(returns, risk_free_annual=0.0, periods_per_year=TRADING_DAYS):
	sd = stdev(returns)
	if sd == 0:
		return 0.0
	excess = mean(returns) - risk_free_annual / periods_per_year
	return excess / sd * math.sqrt(periods_per_year)


def sortino_ratio(returns, risk_free_annual=0.0, periods_per_year=TRADING_DAYS):
	r = _clean(returns)
	if not r:
		return 0.0
	target = risk_free_annual / periods_per_year
	downside = [min(0.0, x - target) ** 2 for x in r]
	dd = math.sqrt(sum(downside) / len(r))
	if dd == 0:
		return 0.0
	return (mean(r) - target) / dd * math.sqrt(periods_per_year)


def max_drawdown(values):
	"""Return (max_drawdown_decimal, peak_index, trough_index) on a value series."""
	peak_val, peak_idx = None, 0
	best = (0.0, 0, 0)
	for i, v in enumerate(values):
		if peak_val is None or v > peak_val:
			peak_val, peak_idx = v, i
		if peak_val:
			dd = (peak_val - v) / peak_val
			if dd > best[0]:
				best = (dd, peak_idx, i)
	return best


def value_series_from_returns(returns, start=1.0):
	out = [start]
	for r in returns:
		out.append(out[-1] * (1 + r))
	return out


def _tail_count(n, confidence):
	"""Number of observations in the loss tail: ceil((1 - c) * n), at least 1."""
	return max(1, min(n, int(math.ceil((1 - confidence) * n - 1e-9))))


def historical_var(returns, confidence=0.95):
	"""Loss (positive decimal) not exceeded with `confidence` over one period."""
	r = sorted(_clean(returns))
	if not r:
		return 0.0
	k = _tail_count(len(r), confidence)
	return max(0.0, -r[k - 1])


def historical_cvar(returns, confidence=0.95):
	"""Average loss in the worst (1 - confidence) tail."""
	r = sorted(_clean(returns))
	if not r:
		return 0.0
	tail = r[:_tail_count(len(r), confidence)]
	return max(0.0, -sum(tail) / len(tail))


def parametric_var(returns, confidence=0.95):
	z = NormalDist().inv_cdf(confidence)
	return max(0.0, z * stdev(returns) - mean(returns))


def scale_var(one_period_var, horizon_periods):
	"""Square-root-of-time scaling (assumes independent periods)."""
	return one_period_var * math.sqrt(max(1, horizon_periods))


def beta_alpha(returns, benchmark, risk_free_annual=0.0, periods_per_year=TRADING_DAYS):
	"""Return (beta, annualised Jensen alpha, correlation, tracking_error, information_ratio)."""
	pairs = [(a, b) for a, b in zip(returns, benchmark) if a is not None and b is not None]
	if len(pairs) < 2:
		return 0.0, 0.0, 0.0, 0.0, 0.0
	ra = [p[0] for p in pairs]
	rb = [p[1] for p in pairs]
	ma, mb = mean(ra), mean(rb)
	cov = sum((a - ma) * (b - mb) for a, b in pairs) / (len(pairs) - 1)
	var_b = stdev(rb) ** 2
	sd_a = stdev(ra)
	beta = cov / var_b if var_b else 0.0
	rf = risk_free_annual / periods_per_year
	alpha = (ma - rf - beta * (mb - rf)) * periods_per_year
	corr = cov / (sd_a * math.sqrt(var_b)) if sd_a and var_b else 0.0
	active = [a - b for a, b in pairs]
	te = stdev(active) * math.sqrt(periods_per_year)
	ir = (mean(active) * periods_per_year / te) if te else 0.0
	return beta, alpha, corr, te, ir


def time_weighted_returns(dates, holdings_by_date, prices, flows_by_date):
	"""Daily time-weighted returns for a portfolio with external flows.

	dates: sorted list of ISO dates.
	holdings_by_date: {date: {instrument: qty}} positions at END of each date.
	prices: {instrument: {date: price}} (missing dates use last known price).
	flows_by_date: {date: net_contribution}; buys are positive, sales negative.
	Returns (values, returns) where values[i] is end-of-day value of dates[i].
	"""
	last_price = {}
	values = []
	for d in dates:
		for inst, series in prices.items():
			if d in series:
				last_price[inst] = float(series[d])
		v = 0.0
		for inst, qty in holdings_by_date.get(d, {}).items():
			v += float(qty) * last_price.get(inst, 0.0)
		values.append(v)
	returns = []
	for i in range(1, len(values)):
		prev = values[i - 1]
		flow = float(flows_by_date.get(dates[i], 0.0))
		returns.append((values[i] - flow) / prev - 1 if prev else 0.0)
	return values, returns


def weights(market_values: dict) -> dict:
	total = sum(float(v) for v in market_values.values())
	if not total:
		return {k: 0.0 for k in market_values}
	return {k: float(v) / total for k, v in market_values.items()}


def herfindahl(weight_map: dict) -> float:
	"""Herfindahl-Hirschman concentration (0-1). 1 = single holding."""
	return sum(w * w for w in weight_map.values())


def limit_breaches(weight_map: dict, max_single: float, groups: dict | None = None, max_group: float | None = None):
	"""Return a list of breaches: {kind, key, weight, limit}."""
	out = []
	for k, w in weight_map.items():
		if max_single and w > max_single:
			out.append({"kind": "single", "key": k, "weight": w, "limit": max_single})
	if groups and max_group:
		agg = {}
		for k, w in weight_map.items():
			g = groups.get(k) or "Unclassified"
			agg[g] = agg.get(g, 0.0) + w
		for g, w in agg.items():
			if w > max_group:
				out.append({"kind": "group", "key": g, "weight": w, "limit": max_group})
	return out

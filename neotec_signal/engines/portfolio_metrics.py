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


# ---------------------------------------------------------------- money-weighted return
def xirr(cash_flows, guess: float = 0.1):
	"""Annual internal rate of return of dated cash flows (money-weighted return).

	cash_flows: list of (date, amount) from the investor's side: money put in is
	negative, money taken out (sales, income, and the closing value) is positive.
	Uses ACT/365 year fractions; Newton's method with a bisection fallback.
	Returns None when the flows do not change sign."""
	from datetime import date as _date

	flows = []
	for d, a in cash_flows:
		d = d if isinstance(d, _date) else _date.fromisoformat(str(d)[:10])
		if a:
			flows.append((d, float(a)))
	if not flows or not (any(a < 0 for _, a in flows) and any(a > 0 for _, a in flows)):
		return None
	t0 = min(d for d, _ in flows)
	ts = [((d - t0).days / 365.0, a) for d, a in flows]

	def npv(r):
		return sum(a / (1 + r) ** t for t, a in ts)

	def dnpv(r):
		return sum(-t * a / (1 + r) ** (t + 1) for t, a in ts)

	r = guess
	for _ in range(50):
		try:
			f, df = npv(r), dnpv(r)
		except (OverflowError, ZeroDivisionError):
			break
		if df == 0:
			break
		nr = r - f / df
		if nr <= -0.9999:
			break
		if abs(nr - r) < 1e-10:
			return nr
		r = nr
	lo, hi = -0.9999, 10.0
	try:
		flo, fhi = npv(lo), npv(hi)
	except OverflowError:
		return None
	if flo * fhi > 0:
		return None
	for _ in range(200):
		mid = (lo + hi) / 2
		fm = npv(mid)
		if abs(fm) < 1e-9:
			return mid
		if flo * fm < 0:
			hi, fhi = mid, fm
		else:
			lo, flo = mid, fm
	return (lo + hi) / 2


# ---------------------------------------------------------------- drawdown statistics
def drawdown_statistics(values, dates=None, periods_per_year=TRADING_DAYS):
	"""Depth, timing and pain of drawdowns on a value series.

	Returns max_drawdown, peak/trough/recovery index (and date when dates given),
	days_to_trough and days_to_recover (calendar days when dates are ISO strings,
	otherwise periods), current_drawdown, ulcer_index (root-mean-square drawdown)
	and calmar (annualised return / max drawdown)."""
	vals = [float(v) for v in values]
	if len(vals) < 2:
		return {}
	peak = vals[0]
	dds = []
	for v in vals:
		peak = max(peak, v)
		dds.append((peak - v) / peak if peak else 0.0)
	mdd, p_idx, t_idx = max_drawdown(vals)
	rec_idx = None
	if mdd > 0:
		target = vals[p_idx]
		rec_idx = next((i for i in range(t_idx + 1, len(vals)) if vals[i] >= target), None)

	def span(a, b):
		if a is None or b is None:
			return None
		if dates:
			from datetime import date as _date
			da = _date.fromisoformat(str(dates[a])[:10])
			db = _date.fromisoformat(str(dates[b])[:10])
			return (db - da).days
		return b - a

	rets = simple_returns(vals)
	ann = annualised_return(rets, periods_per_year)
	out = {
		"max_drawdown": mdd, "peak_index": p_idx, "trough_index": t_idx, "recovery_index": rec_idx,
		"days_to_trough": span(p_idx, t_idx) if mdd > 0 else 0,
		"days_to_recover": span(t_idx, rec_idx),
		"recovered": rec_idx is not None or mdd == 0,
		"current_drawdown": dds[-1],
		"ulcer_index": math.sqrt(sum(d * d for d in dds) / len(dds)),
		"calmar": ann / mdd if mdd > 0 else None,
	}
	if dates:
		out.update({"peak_date": str(dates[p_idx]), "trough_date": str(dates[t_idx]),
			"recovery_date": str(dates[rec_idx]) if rec_idx is not None else None})
	return out

"""Unit tests for engines added in 0.2.0."""

import math
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from neotec_signal.engines import fixed_income as fi  # noqa: E402
from neotec_signal.engines import portfolio_metrics as pm  # noqa: E402
from neotec_signal.engines import scores, statements  # noqa: E402

CUR = statements.derive({"revenue": 10_000, "cogs": 6_000, "sga": 2_000, "depreciation": 500,
	"interest_expense": 200, "tax_expense": 300, "cash": 1_000, "receivables": 2_000, "inventory": 1_500,
	"ppe_net": 5_000, "payables": 1_200, "short_term_debt": 800, "long_term_debt": 2_000,
	"share_capital": 3_000, "retained_earnings": 2_500, "capex": 700, "cfo": 1_800})


def test_xirr_simple_and_two_step():
	assert pm.xirr([("2025-01-01", -1000), ("2026-01-01", 1100)]) == pytest.approx(0.10, abs=1e-6)
	# 1000 in, 1000 more after a year, 2152.5 out after two years
	r = pm.xirr([("2024-01-01", -1000), ("2025-01-01", -1000), ("2026-01-01", 2152.5)])
	# check the root rather than a closed form (leap year in the span)
	ts = [(0, -1000), (366 / 365, -1000), (731 / 365, 2152.5)]
	assert sum(a / (1 + r) ** t for t, a in ts) == pytest.approx(0, abs=1e-6)
	assert pm.xirr([("2025-01-01", -1000), ("2026-01-01", -10)]) is None


def test_drawdown_statistics():
	st = pm.drawdown_statistics([100, 120, 90, 130], ["2026-01-01", "2026-01-05", "2026-01-10", "2026-01-20"])
	assert st["max_drawdown"] == pytest.approx(0.25)
	assert (st["peak_date"], st["trough_date"], st["recovery_date"]) == ("2026-01-05", "2026-01-10", "2026-01-20")
	assert st["days_to_trough"] == 5 and st["days_to_recover"] == 10 and st["recovered"]
	assert st["ulcer_index"] == pytest.approx(math.sqrt(0.25 ** 2 / 4))
	assert st["current_drawdown"] == 0
	open_dd = pm.drawdown_statistics([100, 80, 90])
	assert open_dd["recovered"] is False and open_dd["current_drawdown"] == pytest.approx(0.10)


def test_springate_zmijewski_grover():
	ta = CUR["total_assets"]
	s = scores.springate(CUR)
	exp = 1.03 * CUR["working_capital"] / ta + 3.07 * CUR["ebit"] / ta + 0.66 * CUR["ebt"] / CUR["current_liabilities"] + 0.4 * CUR["revenue"] / ta
	assert s["score"] == pytest.approx(exp) and s["distress"] is False
	z = scores.zmijewski(CUR)
	x = -4.336 - 4.513 * CUR["net_income"] / ta + 5.679 * CUR["total_liabilities"] / ta - 0.004 * CUR["current_assets"] / CUR["current_liabilities"]
	assert z["score"] == pytest.approx(x) and 0 < z["probability"] < 0.5
	g = scores.grover(CUR)
	assert g["score"] == pytest.approx(1.65 * CUR["working_capital"] / ta + 3.404 * CUR["ebit"] / ta - 0.016 * CUR["net_income"] / ta + 0.057)
	assert g["zone"] == "healthy"
	c = scores.distress_consensus(scores.altman_z2(CUR), s, z, g)
	assert c == {"votes": {"altman": False, "springate": False, "zmijewski": False, "grover": False}, "signals": 0, "models": 4}


def test_eva():
	e = scores.eva(CUR, None, 0.10)
	tax_rate = 300 / CUR["ebt"]
	nopat = CUR["ebit"] * (1 - tax_rate)
	ic = CUR["total_debt"] + CUR["equity"] - CUR["cash"]
	assert e["nopat"] == pytest.approx(nopat) and e["invested_capital"] == pytest.approx(ic)
	assert e["eva"] == pytest.approx(nopat - 0.10 * ic)
	assert e["spread"] == pytest.approx(nopat / ic - 0.10)


def test_duration_and_dv01():
	flows = fi.future_cash_flows(100, 5, "2024-01-01", "2028-01-01", "Annual", "2026-01-01", "ACT/365")
	assert [round(t, 2) for t, _ in flows] == [1.0, 2.0] and flows[-1][1] == pytest.approx(105)
	rm = fi.risk_measures([(1.0, 5.0), (2.0, 105.0)], 0.05, 1)
	assert rm["price"] == pytest.approx(100.0)
	assert rm["macaulay"] == pytest.approx(5 / 1.05 / 100 + 2 * 105 / 1.05 ** 2 / 100)
	assert rm["modified"] == pytest.approx(rm["macaulay"] / 1.05, rel=1e-4)
	assert rm["dv01"] == pytest.approx(rm["modified"] * 100 * 0.0001, rel=1e-3)
	assert rm["convexity"] > 0


def test_at_maturity_and_shock_ladder():
	flows = fi.future_cash_flows(1_000_000, 6, "2026-01-01", "2026-07-01", "At Maturity", "2026-04-01")
	assert len(flows) == 1 and flows[0][1] == pytest.approx(1_000_000 * (1 + 0.06 * 181 / 360))
	ladder = fi.shock_ladder([{"flows": [(1.0, 5.0), (2.0, 105.0)], "yield": 0.05, "m": 1, "value": 1_000_000}])
	by = {r["shift_bp"]: r["value_change"] for r in ladder}
	assert by[100] < 0 < by[-100]
	assert abs(by[-100]) > abs(by[100])  # positive convexity
	assert fi.future_cash_flows(100, 5, "2020-01-01", "2021-01-01", "Annual", "2026-01-01") == []


def test_eva_flags_cash_heavy_company():
	cash_rich = statements.derive({"revenue": 1000, "cogs": 400, "sga": 100, "cash": 10_000, "share_capital": 9_500,
		"retained_earnings": 500, "payables": 100, "receivables": 50, "inventory": 50})
	e = scores.eva(cash_rich, None, 0.10)
	assert e["low_capital_base"] is True
	assert scores.eva(CUR, None, 0.10)["low_capital_base"] is False

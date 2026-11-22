"""Unit tests for the pure engines. Run with: pytest tests/ (no bench needed)."""

import math
import os
import sys
from decimal import Decimal

import numpy as np
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from neotec_signal.engines import (cash_sim, fifo, fixed_income, liquidation, narrative,  # noqa: E402
	portfolio_metrics as pm, ratios, scores, sharia, statements, turbulence, zatca_qr)


# ---------------------------------------------------------------- FIFO
def _row(seq, t, qty=0, price=0, fees=0, amount=0, inst="2222.SR", date=None):
	return {"seq": seq, "type": t, "instrument": inst, "qty": qty, "price": price, "fees": fees,
		"amount": amount, "date": date or f"2026-01-{seq:02d}"}


def test_fifo_worked_example():
	rows = [_row(1, "Buy", 10, 100, 10), _row(2, "Buy", 5, 120, 5), _row(3, "Sell", 12, 150, 6)]
	res = fifo.replay(rows)
	sale = res.realisations[0]
	assert sale.proceeds == Decimal("1794")
	assert sale.cost == Decimal("1252")
	assert sale.gain == Decimal("542")
	pos = res.positions["2222.SR"]
	assert pos.qty == 3 and pos.cost == Decimal("363") and pos.avg_cost == Decimal("121")


def test_fifo_oversell_and_delete_guard():
	rows = [_row(1, "Buy", 10, 100), _row(2, "Sell", 8, 110)]
	assert fifo.validate_candidate(rows, _row(3, "Sell", 5, 110)) is not None
	assert fifo.validate_candidate(rows, remove_seq=1) is not None  # the sell needs this buy
	assert fifo.validate_candidate(rows, remove_seq=2) is None


def test_fifo_maturity_and_income():
	rows = [_row(1, "Buy", 1_000_000, 1, inst="DEP-1"), _row(2, "Profit", amount=12_500, inst="DEP-1"),
		_row(3, "Maturity", inst="DEP-1")]
	res = fifo.replay(rows)
	assert "DEP-1" not in res.positions
	assert res.realised_gain == 0
	assert res.total_income == Decimal("12500")


# ---------------------------------------------------------------- Fixed income
def test_fixed_income_accrual():
	assert fixed_income.profit_at_maturity(1_000_000, 5, "2026-01-01", "2026-04-01") == Decimal(1_000_000) * Decimal("0.05") * Decimal(90) / Decimal(360)
	assert fixed_income.accrued_profit(1_000_000, 6, "2026-01-01", "2026-12-31", "2026-01-31", "ACT/365") == Decimal(1_000_000) * Decimal("0.06") * Decimal(30) / Decimal(365)
	assert fixed_income.year_fraction("2026-01-31", "2026-03-31", "30/360") == Decimal(60) / Decimal(360)


def test_maturity_ladder():
	ladder = fixed_income.maturity_ladder([
		{"name": "A", "face": 100, "rate": 5, "start": "2026-01-01", "maturity": "2026-01-05"},
		{"name": "B", "face": 200, "rate": 5, "start": "2026-01-01", "maturity": "2026-03-01"},
		{"name": "C", "face": 300, "rate": 5, "start": "2026-01-01", "maturity": "2028-01-01"},
	], "2026-01-01")
	assert ladder[0]["principal"] == 100
	assert ladder[2]["principal"] == 200  # 31-90 days
	assert ladder[-1]["principal"] == 300


# ---------------------------------------------------------------- Portfolio metrics
def test_drawdown_var_beta():
	dd, peak, trough = pm.max_drawdown([100, 120, 90, 130])
	assert dd == pytest.approx(0.25) and (peak, trough) == (1, 2)
	r = [0.01, -0.02, 0.015, -0.03, 0.005, 0.02, -0.01, 0.0, 0.01, -0.005]
	assert pm.historical_var(r, 0.9) == pytest.approx(0.03)
	assert pm.historical_cvar(r, 0.8) == pytest.approx(0.025)
	beta, alpha, corr, te, ir = pm.beta_alpha(r, r)
	assert beta == pytest.approx(1.0) and alpha == pytest.approx(0.0) and corr == pytest.approx(1.0)
	assert pm.sharpe_ratio([0.01] * 5) == 0.0  # zero volatility


def test_time_weighted_returns_ignore_flows():
	dates = ["d1", "d2", "d3"]
	holdings = {"d1": {"A": 10}, "d2": {"A": 20}, "d3": {"A": 20}}
	prices = {"A": {"d1": 100, "d2": 100, "d3": 110}}
	flows = {"d2": 1000}  # bought 10 more at 100
	values, rets = pm.time_weighted_returns(dates, holdings, prices, flows)
	assert values == [1000, 2000, 2200]
	assert rets == [pytest.approx(0.0), pytest.approx(0.1)]


def test_concentration():
	w = pm.weights({"A": 60, "B": 40})
	assert pm.herfindahl(w) == pytest.approx(0.52)
	br = pm.limit_breaches(w, 0.5, {"A": "Banks", "B": "Banks"}, 0.9)
	assert {b["kind"] for b in br} == {"single", "group"}


# ---------------------------------------------------------------- Liquidation
def test_optimal_schedule_shapes():
	p = liquidation.impact_from_market(price=50, daily_vol_pct=0.02, spread=0.1, adv=1_000_000)
	neutral = liquidation.optimal_schedule(100_000, 5, p, risk_aversion=0.0)
	assert all(q == pytest.approx(20_000) for q in neutral["trades"])
	averse = liquidation.optimal_schedule(100_000, 5, p, risk_aversion=1e-4)
	assert sum(averse["trades"]) == pytest.approx(100_000)
	assert averse["trades"][0] > averse["trades"][-1]  # front-loaded when risk-averse
	assert averse["expected_cost"] > neutral["expected_cost"]


def test_cash_raise_prefers_maturing_placement():
	plan = liquidation.plan_cash_raise([
		{"name": "DEP-1", "kind": "placement", "qty": 1, "price": 500_000, "avg_cost": 500_000, "maturity_days": 3},
		{"name": "2222.SR", "kind": "listed", "qty": 50_000, "price": 30, "avg_cost": 25, "adv": 2_000_000,
			"spread": 0.05, "daily_vol_pct": 0.015},
	], target=800_000, horizon_days=5, tax_rate_on_gain=0.0)
	assert plan["lines"][0]["name"] == "DEP-1" and plan["lines"][0]["est_cost"] == 0
	assert plan["raised"] == pytest.approx(800_000) and plan["shortfall"] == pytest.approx(0)
	assert plan["lines"][1]["qty"] == pytest.approx(10_000)


def test_cash_raise_shortfall_when_volume_too_thin():
	plan = liquidation.plan_cash_raise([
		{"name": "THIN", "kind": "listed", "qty": 100_000, "price": 10, "avg_cost": 10, "adv": 1000,
			"spread": 0.05, "daily_vol_pct": 0.02}], target=500_000, horizon_days=2, max_participation=0.2)
	assert plan["raised"] == pytest.approx(400 * 10)
	assert plan["shortfall"] == pytest.approx(500_000 - 4000)


# ---------------------------------------------------------------- Statements, ratios, scores
CUR = statements.derive({"revenue": 10_000, "cogs": 6_000, "sga": 2_000, "depreciation": 500,
	"interest_expense": 200, "tax_expense": 300, "cash": 1_000, "receivables": 2_000, "inventory": 1_500,
	"ppe_net": 5_000, "payables": 1_200, "short_term_debt": 800, "long_term_debt": 2_000,
	"share_capital": 3_000, "retained_earnings": 2_500, "capex": 700, "cfo": 1_800})
PREV = statements.derive({"revenue": 9_000, "cogs": 5_500, "sga": 1_900, "depreciation": 450,
	"interest_expense": 220, "tax_expense": 250, "cash": 800, "receivables": 1_800, "inventory": 1_400,
	"ppe_net": 4_800, "payables": 1_100, "short_term_debt": 900, "long_term_debt": 2_200,
	"share_capital": 3_000, "retained_earnings": 1_700, "capex": 600, "cfo": 1_500})


def test_derive_totals():
	assert CUR["net_income"] == 10_000 - 6_000 - 2_000 - 500 - 200 - 300
	assert CUR["total_assets"] == 9_500 and CUR["current_liabilities"] == 2_000
	assert CUR["equity"] == 5_500 and CUR["working_capital"] == 2_500


def test_indirect_cfo():
	cur = dict(CUR)
	cur.pop("cfo")
	d = statements.derive(cur, PREV)
	# NI 1000 + dep 500 - dAR 200 - dInv 100 + dAP 100
	assert d["cfo"] == 1300 and d["cfo_estimated"] == 1


def test_ratios_values():
	vals = {r["code"]: r["value"] for r in ratios.compute_all(CUR, PREV)}
	assert vals["current_ratio"] == pytest.approx(4500 / 2000)
	assert vals["gross_margin"] == pytest.approx(0.4)
	assert vals["dso"] == pytest.approx((2000 + 1800) / 2 / 10_000 * 365)
	assert vals["ccc"] == pytest.approx(vals["dso"] + vals["dio"] - vals["dpo"])
	assert vals["revenue_growth"] == pytest.approx(1 / 9)
	assert len(vals) >= 35


def test_altman():
	z = scores.altman_z2(CUR)
	expected = 6.56 * 2500 / 9500 + 3.26 * 2500 / 9500 + 6.72 * 1500 / 9500 + 1.05 * 5500 / 4000
	assert z["score"] == pytest.approx(expected) and z["zone"] == "safe"


def test_piotroski_and_beneish():
	pio = scores.piotroski(CUR, PREV)
	assert 0 <= pio["score"] <= 9 and len(pio["signals"]) == 9
	same = dict(CUR)
	same["cfo"] = same["net_income"]
	b = scores.beneish(same, same)
	assert b["score"] == pytest.approx(-4.84 + 0.92 + 0.528 + 0.404 + 0.892 + 0.115 - 0.172 - 0.327)
	assert b["flag"] is False
	# inflate receivables sharply -> DSRI up -> flag
	hot = dict(same)
	hot["receivables"] = same["receivables"] * 4
	hot = statements.derive(hot)
	hot["cfo"] = same["net_income"] - 2500
	assert scores.beneish(hot, same)["flag"] is True


def test_dupont_consistency():
	d = scores.dupont(CUR, PREV)
	assert d["roe"] == pytest.approx(d["net_margin"] * d["asset_turnover"] * d["equity_multiplier"])


# ---------------------------------------------------------------- Turbulence
def test_pulse_flags_spike_and_driver():
	rng = np.random.default_rng(1)
	base = rng.normal(0, 1, size=(80, 4)) * [100, 50, 30, 20] + [1000, 500, 300, 200]
	base[-1] = [1000, 500, 300, 200 + 20 * 15]  # group D jumps 15 sigma
	res = turbulence.pulse_series(base.tolist(), ["A", "B", "C", "D"], window=60, min_obs=30)
	last = res[-1]
	assert last["score"] >= 95
	assert last["drivers"][0]["group"] == "D" and last["drivers"][0]["direction"] == "up"
	assert turbulence.level(last["score"]) == "turbulent"
	assert res[10] is None


def test_ledoit_wolf_invertible_with_few_obs():
	x = np.random.default_rng(2).normal(size=(5, 10))
	cov, shrink = turbulence.ledoit_wolf(x)
	assert np.linalg.matrix_rank(cov) == 10 and 0 <= shrink <= 1


# ---------------------------------------------------------------- Cash
def test_cash_sim_deterministic_delays():
	res = cash_sim.simulate(
		opening=100_000, start="2026-01-05", weeks=4,
		receivables=[{"party": "Cust A", "due_date": "2026-01-06", "amount": 50_000}],
		payables=[{"party": "Supp X", "due_date": "2026-01-20", "amount": 120_000}],
		delays={"C::Cust A": [7, 7, 7], "S::Supp X": [0, 0, 0]},
		fixed_items=[{"date": "2026-01-26", "amount": -10_000}], buffer=40_000, n_sims=200)
	w = res["weeks"]
	assert w[0]["p50"] == pytest.approx(100_000)
	assert w[1]["p50"] == pytest.approx(150_000)  # receipt lands day 8
	assert w[2]["p50"] == pytest.approx(30_000)   # supplier paid day 15
	assert w[3]["p50"] == pytest.approx(20_000)
	assert w[2]["breach_prob"] == pytest.approx(1.0)
	assert res["worst_week"]["week"] == 4


def test_collection_priority():
	pr = cash_sim.collection_priority([
		{"party": "Slow", "due_date": "2026-01-10", "amount": 10_000},
		{"party": "Fast", "due_date": "2026-01-10", "amount": 10_000}],
		{"C::Slow": [60, 50, 70], "C::Fast": [0, 1, 2]}, "2026-01-01")
	assert pr[0]["party"] == "Slow"


# ---------------------------------------------------------------- ZATCA QR
def test_qr_roundtrip_and_verify():
	payload = zatca_qr.encode("مؤسسة المورد", "300000000000003", "2026-01-10T10:00:00Z", "1150.00", "150.00")
	fields = zatca_qr.decode(payload)
	assert fields["seller_name"] == "مؤسسة المورد" and fields["phase"] == 1
	ok = zatca_qr.verify(fields, {"vat_number": "300000000000003", "total": 1150, "vat_total": 150,
		"posting_date": "2026-01-11"})
	assert all(c["ok"] for c in ok)
	bad = zatca_qr.verify(fields, {"vat_number": "300000000000003", "total": 1150, "vat_total": 165})
	assert [c["check"] for c in bad if not c["ok"]] == ["vat_total_matches"]


def test_qr_rejects_garbage():
	with pytest.raises(zatca_qr.QRError):
		zatca_qr.decode("not base64 !!")
	assert not zatca_qr.valid_vat_number("123")


# ---------------------------------------------------------------- Sharia
def test_sharia_screen():
	res = sharia.screen({"business_permissible": True, "denominator": 1000, "interest_bearing_debt": 200,
		"interest_bearing_cash": 100, "impermissible_income": 2, "total_income": 100, "dividend": 50})
	assert res["status"] == "Compliant" and res["purification_amount"] == pytest.approx(1.0)
	res2 = sharia.screen({"denominator": 1000, "interest_bearing_debt": 400, "interest_bearing_cash": 0,
		"impermissible_income": 0, "total_income": 100})
	assert res2["status"] == "Non-compliant"
	assert sharia.screen({"denominator": 0})["status"] == "Not screened"


# ---------------------------------------------------------------- Narrative guard
def test_number_guard():
	facts = {"score": 87.4, "cash": 1_250_000, "ratio": 0.226}
	assert narrative.numbers_supported("Pulse is 87 and cash is 1,250,000 (22.6%).", facts)[0]
	ok, bad = narrative.numbers_supported("Cash is 1,900,000.", facts)
	assert not ok and bad == [1_900_000]
	assert "Pulse" in narrative.pulse_text(91, "elevated", [{"group": "Advances", "direction": "up"}])

# Neotec Signal

**Quant intelligence for your own books** — a Frappe / ERPNext app by **Neotec AI** ([neotec.ai](https://neotec.ai)).

Neotec Signal applies proven quantitative-finance methods to the company itself: it reads the ERPNext ledger the way a
risk desk reads a market, and it adds a full corporate treasury portfolio (equities, funds, sukuk, murabaha and time
deposits) that ERPNext does not have.

Version **0.1.0** · Frappe / ERPNext **v15 and v16** · Bilingual **English / Arabic** · Proprietary licence.

---

## What it does

| Capability | What the user gets |
|---|---|
| **Ledger Pulse** | A daily 0–100 score of how unusual today's postings are across the whole ledger, the statement lines driving it, a trend chart and an alert to a chosen role when it turns *turbulent*. |
| **Financial Health Lab** | 35+ ratios (liquidity, efficiency, profitability, solvency, cash quality, growth) for several fiscal years or quarters, plus Altman Z'' (private-company version), Piotroski F-score, Beneish M-score (earnings-manipulation red flag), DuPont ROE and an A–E health grade. |
| **Cash Lab** | A 13-week cash forecast with P10 / P50 / P90 ranges built from every customer's and supplier's real payment delays, the probability of breaching a minimum cash buffer, and a "chase first" collection list. |
| **Treasury Portfolio** | Instruments, prices and submittable treasury transactions with FIFO lots; valuation (placements at principal plus accrued profit), time-weighted returns vs a benchmark, volatility, Sharpe, Sortino, max drawdown, historical VaR and CVaR, beta / alpha, concentration (HHI), limit breaches, 7-day liquidity and a maturity ladder. |
| **Liquidity Plan** | "We need SAR X within N days": picks what to sell or let mature at the lowest estimated cost (market impact + tax on gains), caps sales by daily volume, and gives a day-by-day sell schedule using optimal-execution maths. |
| **Sharia screening aid** | Debt, interest-bearing cash and non-permissible income ratios against configurable thresholds, with purification amount. The ruling stays with the company's Sharia adviser. |
| **Supplier e-invoice QR check** | Decodes the ZATCA QR text on supplier invoices and checks seller VAT number, invoice total and VAT against the Purchase Invoice; can block submission on mismatch to protect input VAT. |
| **Signal Registry** | Every signal has an owner, method, data lineage, limitations and control references; every run is logged; definitions turn *Stale* automatically when they stop running. |
| **Signal Cockpit** | One page with Pulse, Health, Cash, each portfolio and QR / registry status, in English or Arabic. |

### Design rule

Numbers come from deterministic engines; words may come from AI. Optional AI narration (any OpenAI-compatible endpoint,
including an on-premise Neotec AI gateway) is accepted only if every number it writes exists in the computed facts;
otherwise a built-in bilingual narrative is used. The app never posts or submits accounting entries on its own — treasury
journal entries are created as **drafts** for a person to review.

---

## Install

```bash
cd ~/frappe-bench
bench get-app https://github.com/<your-org>/neotec_signal.git   # or copy the folder into apps/
bench --site <site> install-app neotec_signal
bench --site <site> migrate
```

On Frappe Cloud: add the app to the bench group from your GitHub repository and deploy; migrations run automatically.

Installation is idempotent and:

- creates the roles **Signal Manager** and **Signal User**;
- adds the *Supplier e-Invoice QR* section to Purchase Invoice;
- fills Signal Settings defaults and the default company;
- registers the five signals in the Signal Registry;
- builds an automatic **Statement Line Map** for the default company.

Python dependencies: `numpy` (declared in `pyproject.toml`, installed automatically by bench and Frappe Cloud); everything else ships with Frappe / ERPNext.

## First steps

1. **Signal Settings** — check the default company, cash buffer, risk-free rate and (optionally) AI narration.
2. **Statement Line Map** — review how accounts were classified; change any row to override it (edited rows are never
   overwritten by *Re-run Auto-map*).
3. Open **Signal Cockpit** → Menu → *Run Ledger Pulse*, *Run Financial Health*, *Run Cash Forecast*.
4. Treasury: create **Signal Instruments**, load **Signal Prices** (Data Import works well), create a **Treasury
   Portfolio**, then submit **Treasury Transactions**. Use *Take Snapshot* and *Plan Cash Raise* on the portfolio.
5. Add **Recurring Cash Items** (payroll, rent, GOSI, Zakat instalments, loan repayments) to sharpen Cash Lab.

To try everything with sample data:

```bash
bench --site <site> execute neotec_signal.demo.load_sample --kwargs "{'company': 'Your Company'}"
bench --site <site> execute neotec_signal.demo.remove_sample
```

## Schedules

| Job | Frequency |
|---|---|
| Ledger Pulse for every mapped company, portfolio snapshots, registry sweep | daily (long queue) |
| Cash forecast for every mapped company | weekly |
| Financial Health run (last 3 fiscal years) | monthly |

## Structure

```
neotec_signal/
  engines/      pure Python calculations, no Frappe imports (unit-tested)
  services/     ERPNext data extraction and orchestration
  neotec_signal/doctype/   22 DocTypes
  neotec_signal/page/signal_cockpit/   cockpit page
  neotec_signal/workspace/neotec_signal/   workspace
  public/       form scripts and CSS
  translations/ar.csv
tests/          engine unit tests (pytest, no bench needed)
verify_tree.py  structural release guard
```

## Quality gates

```bash
python3 -m pytest tests/        # engine unit tests
python3 verify_tree.py          # DocTypes, hooks, whitelisted calls, translations, naming
bench --site <site> run-tests --app neotec_signal   # integration tests on a bench
```

## Support

support@neotec.ai · Neotec Integrated Solutions, Riyadh

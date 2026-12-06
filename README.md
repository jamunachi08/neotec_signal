# Neotec Signal

**Quant intelligence for your own books** — a Frappe / ERPNext app by **Neotec AI** ([neotec.ai](https://neotec.ai)).

Neotec Signal applies proven quantitative-finance methods to the company itself: it reads the ERPNext ledger the way a
risk desk reads a market, and it adds a full corporate treasury portfolio (equities, funds, sukuk, murabaha and time
deposits) that ERPNext does not have.

Version **0.2.0** · Frappe / ERPNext **v15 and v16** · Bilingual **English / Arabic** · Proprietary licence.

---

## What it does

| Capability | What the user gets |
|---|---|
| **Ledger Pulse** | A daily 0–100 score of how unusual today's postings are across the whole ledger, the statement lines driving it, a trend chart and an alert to a chosen role when it turns *turbulent*. |
| **Financial Health Lab** | 35+ ratios (liquidity, efficiency, profitability, solvency, cash quality, growth) for several fiscal years or quarters, plus Altman Z'' (private-company version), Piotroski F-score, Beneish M-score (earnings-manipulation red flag), Springate, Zmijewski and Grover distress models with a distress consensus, economic value added (ROIC vs WACC), DuPont ROE and an A–E health grade. |
| **Cash Lab** | A 13-week cash forecast with P10 / P50 / P90 ranges built from every customer's and supplier's real payment delays, the probability of breaching a minimum cash buffer, and a "chase first" collection list. |
| **Treasury Portfolio** | Instruments, prices and submittable treasury transactions with FIFO lots; valuation (placements at principal plus accrued profit), time-weighted and money-weighted (IRR) returns vs a benchmark, volatility, Sharpe, Sortino, max drawdown, historical VaR and CVaR, beta / alpha, drawdown depth, duration and recovery (ulcer index, Calmar), concentration (HHI), limit breaches (including matured placements not yet closed), 7-day liquidity, a maturity ladder, and profit-rate sensitivity for sukuk and placements (modified duration, DV01, convexity, ±50/100/200 bp shocks). |
| **Liquidity Plan** | "We need SAR X within N days": picks what to sell or let mature at the lowest estimated cost (market impact + tax on gains), caps sales by daily volume, and gives a day-by-day sell schedule using optimal-execution maths. |
| **Sharia screening aid** | Debt, interest-bearing cash and non-permissible income ratios against configurable thresholds, with purification amount. The ruling stays with the company's Sharia adviser. |
| **Supplier e-invoice QR check** | Decodes the ZATCA QR text on supplier invoices and checks seller VAT number, invoice total and VAT against the Purchase Invoice; can block submission on mismatch to protect input VAT. |
| **Signal Registry** | Every signal has an owner, method, data lineage, limitations and control references; every run is logged; definitions turn *Stale* automatically when they stop running. |
| **MCP server** | Built-in Model Context Protocol endpoint: AI clients (Claude Code, IDE assistants, your own agents) call Neotec Signal tools directly against ERPNext, as the signed-in user, with ready-made review prompts. |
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

## MCP server

Turn it on in **Signal Settings → MCP Server**. Endpoint (stateless streamable HTTP, JSON responses):

```
POST https://<site>/api/method/neotec_signal.mcp_server.mcp
Authorization: token <api_key>:<api_secret>
```

Create the API key on the user who will be the agent (User → API Access) and give that user **Signal User** or
**Signal Manager**. Every call runs with that user's roles and company permissions.

Claude Code:

```bash
claude mcp add --transport http neotec-signal https://<site>/api/method/neotec_signal.mcp_server.mcp \
  --header "Authorization: token <api_key>:<api_secret>"
```

Clients that accept an HTTP MCP server with custom headers (for example VS Code `mcp.json` or Cursor) use the same URL and
header. Clients that only accept OAuth connectors cannot use an API key directly; route them through your own gateway
(`neotec_signal.mcp_server.get_manifest` and `call_tool` expose the same tools in-process).

| Tool | Indicators |
|---|---|
| `ledger_pulse` | get_latest_pulse, get_pulse_trend, get_pulse_drivers |
| `financial_health` | get_ratios, get_scores, get_economic_value_added, get_statements |
| `cash_forecast` | get_cash_summary, get_weekly_forecast, get_collection_priority |
| `treasury` | get_holdings, get_performance, get_risk, get_maturity_ladder, get_rate_sensitivity, get_limit_breaches |
| `liquidity_plan` | plan_cash_raise (creates a plan; needs "Allow Tools That Create Records") |
| `supplier_qr` | get_qr_summary, get_qr_mismatches, check_purchase_invoice |
| `signal_registry` | get_signal_status, get_run_log |
| `search_metrics`, `search_metric_categories`, `search_by_category` | find the right tool and indicator from plain words, abbreviations or typos |

Pass up to five indicators of one tool in a list. Answers are `{"columns": [...], "rows": [[...]], "_notes": [...],
"_sources": [...]}`; rates are decimals. Prompts: `month_end_review`, `treasury_review`, `liquidity_stress`, `board_pack`.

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

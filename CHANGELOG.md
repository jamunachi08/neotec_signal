# Changelog

## 0.2.0 — 2026-12-06

### Added
- MCP server endpoint (`neotec_signal.mcp_server.mcp`): 7 category tools with 24 indicators, fuzzy `search_metrics`,
  category browsing, compact table answers with notes and sources, size cap, 4 guided prompts, per-user permissions,
  read-only by default with an explicit switch for tools that create records; `get_manifest` / `call_tool` for
  in-process use by other apps.
- Financial Health Lab: Springate, Zmijewski and Grover distress models, distress consensus, economic value added
  (NOPAT, invested capital, ROIC, WACC, EVA spread) with a caution when most capital is cash; Cost of Capital setting.
- Treasury snapshots: money-weighted return (IRR since inception), drawdown statistics (current drawdown, days to
  trough and to recovery, ulcer index, Calmar), profit-rate sensitivity for sukuk and placements (modified duration,
  DV01, convexity, parallel shocks), alert for placements past maturity without a Maturity transaction.
- Cockpit shows distress consensus, EVA, money-weighted return, current drawdown and duration / DV01.

### Fixed
- New settings receive their defaults on upgrade (migrate), not only on first install.

## 0.1.0 — 2026-11-22

First release.

### Added
- Ledger Pulse: daily whole-ledger unusual-activity score with driver decomposition, trend and role alert.
- Financial Health Lab: 35+ ratios, Altman Z'' (private firms), Piotroski F-score, Beneish M-score, DuPont, A–E grade.
- Cash Lab: 13-week Monte Carlo cash forecast from party payment behaviour, buffer-breach probability, collection priority, recurring cash items.
- Treasury Portfolio: instruments, prices, submittable transactions with locked FIFO ledger validation, snapshots with
  time-weighted returns, risk statistics, VaR / CVaR, limits, 7-day liquidity and maturity ladder; draft journal entries.
- Liquidity Plan: lowest-cost cash raise across holdings with optimal-execution sell schedules.
- Sharia screening aid for equities with purification amount.
- Supplier e-invoice QR check on Purchase Invoice, with optional submit block.
- Signal Registry with run log and automatic stale detection.
- Signal Cockpit page and Neotec Signal workspace; English and Arabic.
- Optional AI narration through an OpenAI-compatible endpoint with a number guard.
- Sample data loader (`neotec_signal.demo`).

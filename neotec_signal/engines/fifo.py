"""FIFO lot accounting for treasury holdings.

Rules
- BUY appends a lot; per-unit lot cost = price + fees / qty (fees capitalised).
- SELL consumes the oldest lots first; proceeds = qty * price - fees;
  realised gain = proceeds - FIFO cost.
- MATURITY behaves like a SELL of the whole remaining quantity at the given price
  (normally par = 1 per unit of face value).
- INCOME (dividend, profit, coupon) and FEE rows do not change quantities; they are
  totalled separately.
- Overselling raises LedgerError, so callers can reject the write before saving.

The whole ledger is replayed every time: holdings are never stored as truth.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass, field
from decimal import Decimal, getcontext

getcontext().prec = 34

BUY_TYPES = {"Buy"}
SELL_TYPES = {"Sell", "Maturity"}
INCOME_TYPES = {"Dividend", "Profit", "Coupon"}
FEE_TYPES = {"Fee"}
ALL_TYPES = BUY_TYPES | SELL_TYPES | INCOME_TYPES | FEE_TYPES


class LedgerError(ValueError):
	"""Raised when a ledger cannot be replayed (oversell, bad row)."""


def D(value) -> Decimal:
	if value is None or value == "":
		return Decimal(0)
	if isinstance(value, Decimal):
		return value
	return Decimal(str(value))


@dataclass
class Lot:
	qty: Decimal
	unit_cost: Decimal
	date: str


@dataclass
class Position:
	instrument: str
	qty: Decimal
	cost: Decimal

	@property
	def avg_cost(self) -> Decimal:
		return self.cost / self.qty if self.qty else Decimal(0)


@dataclass
class Realisation:
	instrument: str
	date: str
	qty: Decimal
	proceeds: Decimal
	cost: Decimal

	@property
	def gain(self) -> Decimal:
		return self.proceeds - self.cost


@dataclass
class LedgerResult:
	positions: "OrderedDict[str, Position]" = field(default_factory=OrderedDict)
	realisations: list = field(default_factory=list)
	income: dict = field(default_factory=dict)
	fees: dict = field(default_factory=dict)
	lots: dict = field(default_factory=dict)

	@property
	def realised_gain(self) -> Decimal:
		return sum((r.gain for r in self.realisations), Decimal(0))

	@property
	def total_income(self) -> Decimal:
		return sum(self.income.values(), Decimal(0))


def _validate(row: dict) -> None:
	ttype = row.get("type")
	if ttype not in ALL_TYPES:
		raise LedgerError(f"Unknown transaction type: {ttype}")
	if not row.get("instrument"):
		raise LedgerError("Instrument is required")
	if ttype in BUY_TYPES | {"Sell"}:
		if D(row.get("qty")) <= 0 or D(row.get("price")) <= 0:
			raise LedgerError(f"{ttype} needs a positive quantity and price")
	if D(row.get("fees")) < 0:
		raise LedgerError("Fees cannot be negative")


def replay(rows: list[dict]) -> LedgerResult:
	"""Replay ledger rows sorted by (date, seq). Each row is a dict with keys:
	type, instrument, date (ISO), qty, price, fees, amount, seq (tie breaker)."""
	ordered = sorted(rows, key=lambda r: (str(r.get("date")), r.get("seq") or 0))
	lots: dict[str, deque] = OrderedDict()
	result = LedgerResult()

	for row in ordered:
		_validate(row)
		ttype, inst, date = row["type"], row["instrument"], str(row.get("date"))
		qty, price, fees = D(row.get("qty")), D(row.get("price")), D(row.get("fees"))

		if ttype in BUY_TYPES:
			lots.setdefault(inst, deque()).append(Lot(qty, price + fees / qty, date))
		elif ttype in SELL_TYPES:
			queue = lots.get(inst)
			held = sum((lot.qty for lot in queue), Decimal(0)) if queue else Decimal(0)
			if ttype == "Maturity":
				if qty <= 0:
					qty = held
				if price <= 0:
					price = Decimal(1)
			if not queue or held <= 0:
				raise LedgerError(f"No holding of {inst} to sell on {date}")
			if qty > held:
				raise LedgerError(f"Sale of {qty} {inst} on {date} exceeds holding of {held}")
			remaining, cost = qty, Decimal(0)
			while remaining > 0:
				lot = queue[0]
				take = min(remaining, lot.qty)
				cost += take * lot.unit_cost
				remaining -= take
				if take == lot.qty:
					queue.popleft()
				else:
					lot.qty -= take
			if not queue:
				del lots[inst]
			proceeds = qty * price - fees
			result.realisations.append(Realisation(inst, date, qty, proceeds, cost))
		elif ttype in INCOME_TYPES:
			amount = D(row.get("amount")) - fees
			result.income[inst] = result.income.get(inst, Decimal(0)) + amount
		elif ttype in FEE_TYPES:
			amount = D(row.get("amount")) or fees
			result.fees[inst] = result.fees.get(inst, Decimal(0)) + amount

	for inst, queue in lots.items():
		qty = sum((lot.qty for lot in queue), Decimal(0))
		cost = sum((lot.qty * lot.unit_cost for lot in queue), Decimal(0))
		result.positions[inst] = Position(inst, qty, cost)
	result.lots = {k: list(v) for k, v in lots.items()}
	return result


def validate_candidate(existing: list[dict], candidate: dict | None = None, remove_seq=None) -> str | None:
	"""Return an error message if adding `candidate` (or removing the row whose
	seq == remove_seq) would break the ledger; otherwise None.

	A removal is allowed when the ledger was already broken, so users can repair
	legacy data."""
	rows = [r for r in existing if remove_seq is None or r.get("seq") != remove_seq]
	if candidate:
		rows = rows + [candidate]
	try:
		replay(rows)
		return None
	except LedgerError as exc:
		if remove_seq is not None:
			try:
				replay(existing)
			except LedgerError:
				return None
		return str(exc)

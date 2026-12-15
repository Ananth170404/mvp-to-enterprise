"""What each plan includes and costs (guide Chapter 12).

Prices are in rupees, monthly, before GST, because Ledgerline's customers are
Indian businesses. Our costs are in dollars (AWS, Gemini); app.cost_report
converts at a stated rate, so margin is in one currency.

A plan is:
  price             the monthly fee
  included          invoices a month the fee covers
  overage           the price of each invoice past `included`; None = a hard cap
                    (the upload is refused until the month ends or they upgrade)
  features          what else the plan unlocks (entitlements), checked in code

The numbers came from the unit economics in guide 12: every invoice must be
priced well above what it costs us at the volumes we expect, and the trial's
cap bounds what a free tenant can cost us in a month. Change them here, not
in code that uses them.
"""

from dataclasses import dataclass
from decimal import Decimal

_D = Decimal


@dataclass(frozen=True)
class Plan:
    name: str
    title: str
    price_inr: Decimal
    included: int
    overage_inr: Decimal | None
    features: frozenset[str] = frozenset()

    @property
    def hard_cap(self) -> bool:
        return self.overage_inr is None

    def charge_inr(self, invoices: int) -> Decimal:
        """The month's bill for this many metered invoices (before GST)."""
        over = max(0, invoices - self.included)
        return self.price_inr + over * (self.overage_inr or _D(0))


PLANS: dict[str, Plan] = {
    "trial": Plan("trial", "Trial", _D("0"), 25, None),
    "starter": Plan("starter", "Starter", _D("2499"), 300, _D("10")),
    "pro": Plan("pro", "Pro", _D("9999"), 1500, _D("7"), frozenset({"agent"})),
}
DEFAULT_PLAN = "trial"


def get_plan(name: str | None) -> Plan:
    return PLANS.get(name or DEFAULT_PLAN, PLANS[DEFAULT_PLAN])

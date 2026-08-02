"""
finance.py — spending, savings, subscriptions and net worth.

SOURCE IS PLUGGABLE, ON PURPOSE.

Truly free bank APIs barely exist any more: Plaid's free tier is sandbox
only, GoCardless closed to new signups. The realistic options are Teller
(100 free live connections, US) or SimpleFIN ($15/yr). Both are decisions
about letting a third party near your accounts, and that decision should not
block building the analytics.

So the analytics work against a normalised Txn list, and where those come
from is a config choice:

    NOVA_FINANCE_SOURCE=csv       drop statement exports in ./statements/
    NOVA_FINANCE_SOURCE=sheets    a Google Sheet you already have auth for
    NOVA_FINANCE_SOURCE=teller    real bank sync  (adapter stub below)

A note on why recurring-charge detection matters most: people underestimate
their subscriptions by a wide margin, and it is the one finding that
reliably changes behaviour. Spending-by-category tells you what you already
suspected; a list of eleven live subscriptions totalling $180/mo does not.
"""

from __future__ import annotations

import csv
import glob
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATEMENTS_DIR = os.getenv("NOVA_STATEMENTS_DIR", os.path.join(BASE_DIR, "statements"))
SOURCE = os.getenv("NOVA_FINANCE_SOURCE", "csv").lower().strip()


@dataclass
class Txn:
    date: date
    description: str
    amount: float          # negative = money out, positive = money in
    account: str = ""
    category: str = ""

    @property
    def outflow(self) -> float:
        return -self.amount if self.amount < 0 else 0.0


# ── categorisation ────────────────────────────────────────────────────────
# Deliberately simple keyword rules rather than an LLM call: this runs over
# hundreds of transactions, must be deterministic, and must work offline.
RULES: dict[str, tuple[str, ...]] = {
    "groceries":  ("safeway", "trader joe", "whole foods", "costco", "qfc", "kroger",
                   "grocery", "h mart", "patel", "market"),
    "dining":     ("restaurant", "cafe", "coffee", "starbucks", "chipotle", "doordash",
                   "uber eats", "grubhub", "pizza", "sushi", "taco", "mcdonald"),
    "transport":  ("uber", "lyft", "shell", "chevron", "exxon", "gas", "parking",
                   "orca", "transit", "toll", "76 ", "arco"),
    "car":        ("insurance", "geico", "progressive", "state farm", "autozone",
                   "oreilly", "jiffy lube", "dmv", "les schwab"),
    "subscriptions": ("netflix", "spotify", "hulu", "disney", "youtube premium",
                      "icloud", "google one", "adobe", "github", "openai", "chatgpt",
                      "claude", "notion", "dropbox", "amazon prime", "patreon"),
    "utilities":  ("comcast", "xfinity", "verizon", "t-mobile", "at&t", "puget",
                   "seattle city light", "water", "electric", "internet"),
    "shopping":   ("amazon", "target", "walmart", "best buy", "ikea", "nordstrom",
                   "ebay", "etsy"),
    "health":     ("pharmacy", "cvs", "walgreens", "clinic", "dental", "doctor",
                   "gym", "fitness", "planet fitness", "la fitness"),
    "income":     ("payroll", "direct dep", "deposit", "salary", "refund", "zelle from"),
    "transfer":   ("transfer", "venmo", "cash app", "paypal", "zelle"),
    "housing":    ("rent", "mortgage", "hoa", "apartment", "property"),
    "education":  ("tuition", "udemy", "coursera", "university", "textbook",
                   "certification", "pearson", "microsoft learn"),
}


def categorise(desc: str) -> str:
    d = desc.lower()
    for cat, keys in RULES.items():
        if any(k in d for k in keys):
            return cat
    return "other"


def _merchant(desc: str) -> str:
    """Strip the noise banks add so the same merchant groups together."""
    d = desc.upper()
    d = re.sub(r"\b\d{4,}\b", " ", d)                      # card / ref numbers
    d = re.sub(r"\b\d{1,2}/\d{1,2}\b", " ", d)             # inline dates
    d = re.sub(r"(POS |DEBIT |CREDIT |PURCHASE |PAYMENT |RECURRING |ACH )", " ", d)
    d = re.sub(r"[^A-Z ]", " ", d)
    d = re.sub(r"\s+", " ", d).strip()
    return " ".join(d.split()[:3])


# ── sources ───────────────────────────────────────────────────────────────

DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%b %d, %Y", "%Y/%m/%d")


def _parse_date(s: str) -> date | None:
    s = (s or "").strip()
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def _parse_amount(row: dict, headers: list[str]) -> float | None:
    """
    Banks disagree wildly here. Some use one signed Amount column, some use
    separate Debit/Credit columns, some make outflows positive. Handle all
    three rather than assuming.
    """
    def num(v):
        v = (v or "").strip().replace("$", "").replace(",", "")
        if not v:
            return None
        neg = v.startswith("(") and v.endswith(")")
        v = v.strip("()")
        try:
            f = float(v)
        except ValueError:
            return None
        return -f if neg else f

    for key in headers:
        k = key.lower().strip()
        if k in ("amount", "transaction amount", "amt"):
            a = num(row.get(key))
            if a is not None:
                return a

    debit = credit = None
    for key in headers:
        k = key.lower().strip()
        if k in ("debit", "withdrawal", "withdrawals", "money out"):
            debit = num(row.get(key))
        if k in ("credit", "deposit", "deposits", "money in"):
            credit = num(row.get(key))
    if debit:
        return -abs(debit)
    if credit:
        return abs(credit)
    return None


def from_csv(folder: str | None = None) -> list[Txn]:
    """
    Read every CSV in the statements folder. Column names vary by bank, so
    headers are matched loosely rather than hard-coded.
    """
    folder = folder or STATEMENTS_DIR
    out: list[Txn] = []
    if not os.path.isdir(folder):
        return out

    for path in glob.glob(os.path.join(folder, "*.csv")):
        account = os.path.splitext(os.path.basename(path))[0]
        try:
            with open(path, newline="", encoding="utf-8-sig", errors="ignore") as f:
                reader = csv.DictReader(f)
                headers = reader.fieldnames or []
                dcol = next((h for h in headers
                             if h.lower().strip() in
                             ("date", "transaction date", "posted date", "post date")), None)
                ncol = next((h for h in headers
                             if h.lower().strip() in
                             ("description", "name", "merchant", "payee", "details",
                              "transaction description")), None)
                if not dcol or not ncol:
                    continue

                for row in reader:
                    d = _parse_date(row.get(dcol, ""))
                    amt = _parse_amount(row, headers)
                    desc = (row.get(ncol) or "").strip()
                    if d and amt is not None and desc:
                        out.append(Txn(d, desc, amt, account, categorise(desc)))
        except Exception as e:
            print(f"⚠️  could not read {path}: {e}")

    return sorted(out, key=lambda t: t.date)


def from_sheets() -> list[Txn]:
    """A Sheet with Date / Description / Amount columns."""
    try:
        import google_auth

        sheet_id = os.getenv("NOVA_FINANCE_SHEET_ID", "")
        if not sheet_id:
            return []
        tab = os.getenv("NOVA_FINANCE_SHEET_TAB", "Transactions")
        r = google_auth.sheets().spreadsheets().values().get(
            spreadsheetId=sheet_id, range=tab).execute()
        rows = r.get("values") or []
        if len(rows) < 2:
            return []

        hdr = [h.strip() for h in rows[0]]
        out = []
        for raw in rows[1:]:
            row = {hdr[i]: (raw[i] if i < len(raw) else "") for i in range(len(hdr))}
            dcol = next((h for h in hdr if "date" in h.lower()), None)
            ncol = next((h for h in hdr if h.lower() in
                         ("description", "merchant", "name", "payee")), None)
            if not dcol or not ncol:
                continue
            d = _parse_date(row.get(dcol, ""))
            amt = _parse_amount(row, hdr)
            desc = (row.get(ncol) or "").strip()
            if d and amt is not None and desc:
                out.append(Txn(d, desc, amt, "sheet", categorise(desc)))
        return sorted(out, key=lambda t: t.date)
    except Exception as e:
        print(f"⚠️  sheets finance source: {e}")
        return []


def from_teller() -> list[Txn]:
    """
    Real bank sync. Stub until you decide on account linking.

        pip install requests   (already present)
        export TELLER_TOKEN=...            per-enrollment access token
        export TELLER_CERT=/path/cert.pem  Teller requires mTLS

    Teller gives 100 free live connections for personal use. The analytics
    below need no changes when this lands — that is the point of the split.
    """
    return []


def load() -> list[Txn]:
    if SOURCE == "sheets":
        return from_sheets()
    if SOURCE == "teller":
        return from_teller() or from_csv()
    return from_csv()


# ── analytics ─────────────────────────────────────────────────────────────

def month_bounds(when: date | None = None) -> tuple[date, date]:
    d = when or date.today()
    start = d.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


def spending_by_category(txns: list[Txn], start: date, end: date) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for t in txns:
        if start <= t.date <= end and t.amount < 0 and t.category not in ("transfer",):
            out[t.category] += t.outflow
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def month_summary(txns: list[Txn]) -> dict:
    start, end = month_bounds()
    today = date.today()
    spent = sum(t.outflow for t in txns
                if start <= t.date <= today and t.category != "transfer")
    income = sum(t.amount for t in txns
                 if start <= t.date <= today and t.amount > 0 and t.category != "transfer")

    days_in = (end - start).days + 1
    days_done = max(1, (today - start).days + 1)
    pace = spent / days_done * days_in         # projected month total

    budget = float(os.getenv("NOVA_MONTHLY_BUDGET", "0") or 0)
    out = {
        "spent": round(spent, 2),
        "income": round(income, 2),
        "net": round(income - spent, 2),
        "projected": round(pace, 2),
        "days_left": max(0, (end - today).days),
        "by_category": {k: round(v, 2) for k, v in
                        spending_by_category(txns, start, today).items()},
    }
    if budget:
        out["budget"] = budget
        out["budget_used_pct"] = round(spent / budget * 100)
        out["on_pace"] = pace <= budget
        out["daily_allowance"] = round(max(0.0, budget - spent) /
                                       max(1, out["days_left"]), 2)
    return out


def recurring(txns: list[Txn], min_hits: int = 3) -> list[dict]:
    """
    Find repeating charges: same merchant, similar amount, roughly monthly.

    Requires a consistent interval rather than just repetition — groceries
    repeat too, but not every 30 days for the same amount.
    """
    groups: dict[str, list[Txn]] = defaultdict(list)
    for t in txns:
        if t.amount < 0 and t.category != "transfer":
            groups[_merchant(t.description)].append(t)

    found = []
    for merchant, items in groups.items():
        if len(items) < min_hits or not merchant:
            continue
        items.sort(key=lambda x: x.date)

        amounts = [i.outflow for i in items]
        avg = sum(amounts) / len(amounts)
        if avg <= 0:
            continue
        # amounts must be close: subscriptions do not vary much
        if max(abs(a - avg) for a in amounts) > max(1.5, avg * 0.20):
            continue

        gaps = [(items[i + 1].date - items[i].date).days for i in range(len(items) - 1)]
        if not gaps:
            continue
        avg_gap = sum(gaps) / len(gaps)
        if not (25 <= avg_gap <= 35 or 6 <= avg_gap <= 8 or 350 <= avg_gap <= 380):
            continue
        if max(abs(g - avg_gap) for g in gaps) > 6:
            continue

        period = "weekly" if avg_gap < 10 else "yearly" if avg_gap > 300 else "monthly"
        monthly = avg if period == "monthly" else avg * 4.33 if period == "weekly" else avg / 12

        cat = items[-1].category
        found.append({
            "merchant": merchant.title(),
            "amount": round(avg, 2),
            "period": period,
            "monthly_equiv": round(monthly, 2),
            "count": len(items),
            "last": items[-1].date.isoformat(),
            "next_due": (items[-1].date + timedelta(days=round(avg_gap))).isoformat(),
            "category": cat,
            # Rent and utilities repeat, but you cannot cancel them. Lumping
            # them in with Netflix produced "4 subscriptions totalling $1,500"
            # — technically true, completely useless. Only discretionary
            # charges belong in the number you might act on.
            "kind": "bill" if cat in FIXED_BILLS else "subscription",
        })

    return sorted(found, key=lambda r: -r["monthly_equiv"])


# recurring but not cancellable
FIXED_BILLS = {"housing", "utilities", "car", "health", "education"}


def subscriptions(txns: list[Txn]) -> list[dict]:
    """Only the discretionary recurring charges — the ones worth reviewing."""
    return [r for r in recurring(txns) if r["kind"] == "subscription"]


def fixed_bills(txns: list[Txn]) -> list[dict]:
    return [r for r in recurring(txns) if r["kind"] == "bill"]


def savings_goal() -> dict:
    """
        export NOVA_GOAL_NAME="Japan trip"
        export NOVA_GOAL_AMOUNT=3000
        export NOVA_GOAL_DATE=2026-10-01
        export NOVA_GOAL_SAVED=850
    """
    name = os.getenv("NOVA_GOAL_NAME", "")
    if not name:
        return {}
    try:
        target = float(os.getenv("NOVA_GOAL_AMOUNT", "0") or 0)
        saved = float(os.getenv("NOVA_GOAL_SAVED", "0") or 0)
        by = datetime.strptime(os.getenv("NOVA_GOAL_DATE", ""), "%Y-%m-%d").date()
    except Exception:
        return {}
    if target <= 0:
        return {}

    days = max(0, (by - date.today()).days)
    months = max(0.1, days / 30.44)
    remaining = max(0.0, target - saved)
    return {
        "name": name, "target": target, "saved": saved,
        "remaining": round(remaining, 2),
        "pct": round(saved / target * 100),
        "days_left": days,
        "monthly_needed": round(remaining / months, 2),
        "by": by.isoformat(),
    }


def net_worth(txns: list[Txn]) -> dict:
    """
    Balance per account, derived from transaction flow. Honest about its own
    limits: without opening balances this is net movement, not true worth.
    Real balances need a bank connection.
    """
    bal: dict[str, float] = defaultdict(float)
    for t in txns:
        bal[t.account or "unknown"] += t.amount
    return {
        "accounts": {k: round(v, 2) for k, v in bal.items()},
        "total_flow": round(sum(bal.values()), 2),
        "note": "net movement, not true balance — needs a bank connection",
    }


def overview() -> dict:
    txns = load()
    if not txns:
        return {"empty": True, "source": SOURCE, "statements_dir": STATEMENTS_DIR}
    all_rec = recurring(txns)
    subs = [r for r in all_rec if r["kind"] == "subscription"]
    bills = [r for r in all_rec if r["kind"] == "bill"]
    return {
        "empty": False,
        "source": SOURCE,
        "count": len(txns),
        "range": [txns[0].date.isoformat(), txns[-1].date.isoformat()],
        "month": month_summary(txns),
        "subscriptions": subs,
        "subs_monthly_total": round(sum(s["monthly_equiv"] for s in subs), 2),
        "bills": bills,
        "bills_monthly_total": round(sum(b["monthly_equiv"] for b in bills), 2),
        "goal": savings_goal(),
        "net_worth": net_worth(txns),
    }


def summary() -> str:
    """One spoken paragraph for the model."""
    o = overview()
    if o.get("empty"):
        return (f"No transactions loaded. Drop bank CSV exports in "
                f"{o['statements_dir']} and I will read them.")

    m = o["month"]
    parts = [f"This month you have spent ${m['spent']:,.0f}"]
    if "budget" in m:
        parts.append(f"of a ${m['budget']:,.0f} budget ({m['budget_used_pct']}%)")
        parts.append("on pace" if m["on_pace"]
                     else f"projecting ${m['projected']:,.0f}, over budget")
    top = list(m["by_category"].items())[:3]
    if top:
        parts.append("mostly " + ", ".join(f"{k} ${v:,.0f}" for k, v in top))
    if o["subscriptions"]:
        parts.append(f"{len(o['subscriptions'])} subscriptions costing "
                     f"${o['subs_monthly_total']:,.0f} a month")
    g = o.get("goal") or {}
    if g:
        parts.append(f"{g['name']} is {g['pct']}% funded, "
                     f"${g['monthly_needed']:,.0f}/month to make {g['by']}")
    return ". ".join(parts) + "."


if __name__ == "__main__":
    import json

    print(json.dumps(overview(), indent=2, default=str))
    print("\n" + summary())

"""Customer documents: a quote, or an order confirmation, as one printable HTML page.

The page stands alone (no scripts, no external files) so the browser's "Print" turns it into
a PDF. Internal figures (costs, margins, notes) never appear on it.
"""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from ..db.models import Order
from . import orders
from . import settings as settings_svc


def money(value: float, currency: str) -> str:
    return f"{value:,.2f}\u00a0{html.escape(currency)}"


def _date(value: datetime | None) -> str:
    return value.astimezone().strftime("%d %b %Y") if value else ""


def _lines(text: str) -> str:
    return "<br>".join(html.escape(part) for part in text.splitlines() if part.strip())


def order_document(s: Session, o: Order, now: datetime | None = None) -> str:
    fs = settings_svc.get(s)
    data: dict[str, Any] = orders.to_dict(s, o, fs)
    t = data["totals"]
    cur = fs.currency
    is_quote = o.status == "quote"
    title = "Quote" if is_quote else "Order confirmation"
    now = now or datetime.now(timezone.utc)

    rows = []
    for n, line in enumerate(data["lines"], start=1):
        sku = f" <span class=sku>{html.escape(line['sku'])}</span>" if line["sku"] else ""
        priced = line["unit_price"] is not None
        rows.append(
            f"<tr><td>{n}</td><td>{html.escape(line['description'])}{sku}</td>"
            f"<td>{line['quantity']}</td>"
            f"<td>{money(line['unit_price'], cur) if priced else '&ndash;'}</td>"
            f"<td>{money(line['amount'], cur) if priced else '&ndash;'}</td></tr>"
        )
    if not rows:
        rows.append("<tr><td colspan=5 class=empty>No lines.</td></tr>")

    sums = []
    if t["adjustment"]:
        sums.append(("Lines", money(t["lines_net"], cur)))
        label = "Discount" if t["adjustment"] < 0 else "Adjustment"
        sums.append((label, money(t["adjustment"], cur)))
    if t["tax_pct"]:
        sums.append(("Net", money(t["net"], cur)))
        sums.append((f"{html.escape(t['tax_label'])} {t['tax_pct']:g}%", money(t["tax"], cur)))
    sums.append(("Total", money(t["gross"], cur)))
    sums_html = "".join(
        f"<tr{' class=total' if label == 'Total' else ''}><td>{label}</td><td>{value}</td></tr>"
        for label, value in sums
    )

    facts = [("Reference", html.escape(o.reference)), ("Date", _date(now))]
    if is_quote and o.valid_until:
        facts.append(("Valid until", _date(o.valid_until)))
    if o.due_at:
        facts.append(("Delivery by" if not is_quote else "Requested by", _date(o.due_at)))
    facts_html = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in facts)

    customer = ""
    if o.customer is not None:
        email = f"<br>{html.escape(o.customer.email)}" if o.customer.email else ""
        customer = f"<div class=to><h2>For</h2><p>{html.escape(o.customer.name)}{email}</p></div>"
    business = html.escape(fs.business_name) or "&nbsp;"
    details = f"<p class=details>{_lines(fs.business_details)}</p>" if fs.business_details else ""
    draft = (
        ""
        if t["priced"]
        else "<p class=draft>Draft: at least one line has no price yet, so the total is incomplete.</p>"
    )
    footer = f"<p class=terms>{_lines(fs.quote_footer)}</p>" if fs.quote_footer else ""

    return f"""<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>{title} {html.escape(o.reference)}</title>
<style>
body{{font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;max-width:820px;margin:2.5rem auto;padding:0 1.25rem;color:#1d232b}}
header{{display:flex;justify-content:space-between;gap:2rem;align-items:flex-start;margin-bottom:2rem}}
h1{{font-size:1.6rem;margin:0 0 .25rem}} h2{{font-size:.75rem;text-transform:uppercase;letter-spacing:.06em;color:#5b6573;margin:0 0 .25rem}}
.business{{font-size:1.15rem;font-weight:600;margin:0}} .details,.to p{{margin:.15rem 0 0;color:#3a424d}}
.facts td{{padding:2px 0}} .facts td:first-child{{color:#5b6573;padding-right:1.25rem}}
.to{{margin-bottom:1.5rem}}
table.lines{{border-collapse:collapse;width:100%;margin:.5rem 0 1rem}}
.lines th,.lines td{{text-align:left;padding:8px;border-bottom:1px solid #e3e7ec;vertical-align:top}}
.lines th{{font-size:.75rem;text-transform:uppercase;letter-spacing:.05em;color:#5b6573}}
.lines td:nth-child(n+3),.lines th:nth-child(n+3){{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
.sku{{color:#6b7480;font-size:.85em;margin-left:.4em}} .empty{{color:#6b7480;text-align:left!important}}
table.sums{{margin-left:auto;border-collapse:collapse;min-width:280px}}
.sums td{{padding:4px 8px;font-variant-numeric:tabular-nums}} .sums td:last-child{{text-align:right;white-space:nowrap}}
.sums .total td{{font-weight:700;font-size:1.1rem;border-top:2px solid #1d232b;padding-top:8px}}
.draft{{background:#fff7dd;color:#6d5200;padding:8px 12px;border-radius:6px}}
.terms{{margin-top:2.5rem;color:#3a424d}} footer{{margin-top:2rem;color:#8a93a0;font-size:12px}}
@media print{{body{{margin:0;max-width:none}} .draft{{border:1px solid #c9a200}}}}
</style>
<header>
<div><p class=business>{business}</p>{details}</div>
<div><h1>{title}</h1><table class=facts>{facts_html}</table></div>
</header>
{customer}{draft}
<table class=lines><tr><th>#</th><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th></tr>
{"".join(rows)}</table>
<table class=sums>{sums_html}</table>
{footer}
<footer>{title} {html.escape(o.reference)} · prepared with Print Farm OS</footer>
</html>"""

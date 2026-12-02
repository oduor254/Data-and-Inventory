"""Reconciliation — the money side of Odoo's Reconciliation OS (denri_pos_reconcile
+ denri_reconcile_spa): every mobile-money payment the shop tills receive, what
it was matched to, what is still open, and how it ties to the till sales
(queries.RECON_*)."""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from lib import auth, db, filters, grid, queries, theme

st.set_page_config(page_title=auth.page_title("Reconciliation"), page_icon="💳", layout="wide")

auth.require_login()

st.title("💳 Reconciliation")
st.caption("Every M-Pesa payment a shop's till receives (SasaPay, KopoKopo, Little Pay), the sale it was "
           "matched to, what is still unexplained, and whether the money ties to what the tills recorded.")

connected, detail = db.check_connection()
if not connected:
    st.error(f"Could not connect to Postgres: {detail}", icon="🚫")
    st.stop()

MATCHED, OPEN = theme.CATEGORICAL[1], theme.STATUS["critical"]
AGES = [("Today", 1), ("1 to 3 days", 4), ("4 to 7 days", 8), ("8 to 30 days", 31), ("Over 30 days", 1e9)]
AGE_COLOURS = [theme.STATUS["good"], theme.STATUS["warning"], theme.STATUS["serious"],
               theme.STATUS["critical"], "#8f2a2a"]
key = lambda s: s.str.lower().str.replace(" ", "")  # "Star Mall" (till) == "Starmall" (provider)


def ksh(v: float) -> str:
    return f"KSh {v:,.0f}"


def _kpis(items: list[tuple[str, str, str | None, str]]) -> None:
    for col, (label, value, note, says) in zip(st.columns(len(items)), items):
        with col.container(border=True):
            st.metric(label, value, note, delta_color="off")
            st.caption(says)


def _bars(y: pd.Series, x: pd.Series, title: str, colours, text: list[str], height: int = 300) -> None:
    fig = go.Figure(go.Bar(y=y, x=x, orientation="h", marker=dict(color=colours, cornerradius=4),
                           text=text, textposition="outside", cliponaxis=False))
    theme.apply_layout(fig, show_legend=False)
    fig.update_layout(title=title, height=height, xaxis=dict(showticklabels=False, showgrid=False),
                      yaxis=dict(autorange="reversed"), hovermode=False)
    theme.show(fig, width="stretch")


# ------------------------------------------------------------ scope ---
c1, c2, c3 = st.columns([4, 2, 1])
with c1:
    start, end = filters.date_range_control("recon", default="This Week")
pay = db.run_query(queries.RECON_PAYMENTS, {"start_date": start, "end_date": end})
till = db.run_query(queries.RECON_TILL_SALES, {"start_date": start, "end_date": end})
open_all = db.run_query(queries.RECON_OPEN)
with c2:
    shops = sorted(set(pay["Shop"]) | set(open_all["Shop"]))
    shop = st.selectbox("Shop", ["All shops"] + shops, key="recon_shop")
with c3:
    db.refresh_button(key="recon_refresh")
if shop != "All shops":
    pay, open_all = pay[pay["Shop"] == shop], open_all[open_all["Shop"] == shop]
    till = till[key(till["Shop"]) == shop.lower().replace(" ", "")]

if pay.empty and open_all.empty:
    st.info("No payments received in this period.")
    st.stop()

live = pay[pay["Status"] != "Ignored"]
matched, unmatched = live[live["Status"] == "Matched"], live[live["Status"] == "Unmatched"]
received = live["Amount"].sum()
rate = matched["Amount"].sum() / received if received else 0
auto = (matched["How"] != "Manual").mean() if len(matched) else 0
gap = received - till["Till Sales"].sum()
newest = pd.to_datetime(pay["Date"].astype(str) + " " + pay["Time"]).max() if len(pay) else None
st.caption(f"Period {start:%d %b} to {end:%d %b %Y}" +
           (f" · last payment received {newest:%a %d %b, %H:%M}" if newest is not None else ""))

_kpis([
    ("Money Received", ksh(received), f"{len(live):,} payments",
     "Mobile money that landed on the shop tills in the period."),
    ("Matched", f"{rate:.1%}", ksh(matched["Amount"].sum()),
     "Share of that money tied to a sale, prepayment, repair or refund. The higher the better."),
    ("Unmatched", ksh(unmatched["Amount"].sum()), f"{len(unmatched):,} payments",
     "Money in with no sale behind it yet. Each one needs explaining."),
    ("Matched Automatically", f"{auto:.0%}", f"{(matched['How'] == 'Manual').sum():,} by hand",
     "Matches Odoo made on its own; the rest the finance team matched by hand."),
])
_kpis([
    ("Till Sales Recorded", ksh(till["Till Sales"].sum()), f"{till['Till Payments'].sum():,} till payments",
     "What the shops rang up as paid by M-Pesa (Till No.) in the period."),
    ("Received less Till Sales", ksh(gap), f"{gap / received:+.1%} of money received" if received else None,
     "Above zero: money with no till sale (prepayments, repairs, online). Below zero: sales whose money never came."),
    ("Open Items, All Dates", ksh(open_all["Amount"].sum()), f"{len(open_all):,} payments",
     "Every payment still unmatched, whatever day it came in."),
    ("Older than 7 Days", ksh(open_all.loc[open_all["Days Open"] > 7, "Amount"].sum()),
     f"{(open_all['Days Open'] > 7).sum():,} payments",
     "Old open items are the risky ones: the longer they wait, the harder they are to explain."),
])

SECTIONS = ["📊 Overview", "🏪 Sales vs Money", "🧾 Shop Day", "⚠️ Open Items", "✋ Manual Matches",
            "📖 How it works"]
section = st.segmented_control("Section", SECTIONS, default=SECTIONS[0], key="recon_section",
                               label_visibility="collapsed") or SECTIONS[0]

# --------------------------------------------------------- Overview ---
if section == SECTIONS[0]:
    daily = live.pivot_table(index="Date", columns="Status", values="Amount", aggfunc="sum", fill_value=0)
    daily = daily.reindex(columns=["Matched", "Unmatched"], fill_value=0)
    daily["Rate"] = daily["Matched"] / daily.sum(axis=1)
    with st.container(border=True):
        fig = go.Figure()
        fig.add_bar(x=daily.index, y=daily["Matched"], name="Matched", marker=dict(color=MATCHED))
        fig.add_bar(x=daily.index, y=daily["Unmatched"], name="Unmatched", marker=dict(color=OPEN))
        fig.add_scatter(x=daily.index, y=daily["Rate"], name="Match rate", yaxis="y2", mode="lines+markers",
                        line=dict(color=theme.CATEGORICAL[0], width=2),
                        hovertemplate="%{y:.1%}<extra>Match rate</extra>")
        theme.apply_layout(fig, show_legend=True)
        fig.update_layout(title="Money received each day, and how much of it is matched", barmode="stack",
                          height=380, yaxis=dict(tickprefix="KSh ", tickformat=",.0f"),
                          yaxis2=dict(overlaying="y", side="right", tickformat=".0%", range=[0, 1.05],
                                      showgrid=False))
        theme.show(fig, width="stretch")

    a, b = st.columns(2)
    how = matched["How"].value_counts()
    with a.container(border=True):
        _bars(how.index, how.values, "How payments were matched", theme.CATEGORICAL[0],
              [f"{n:,} · {n / how.sum():.0%}" for n in how.values])
        st.caption("Amount and name: same amount, payer's name matches the sale. Close name: a near-match on "
                   "the name. Split: two or more payments add up to one sale. Manual: matched by finance.")
    to = matched.groupby("Matched To")["Amount"].sum().sort_values(ascending=False)
    with b.container(border=True):
        _bars(to.index, to.values, "What the money was matched to", theme.CATEGORICAL[4],
              [f"{ksh(v)} · {v / to.sum():.0%}" for v in to.values])
        st.caption("Sale: a till receipt. Prepayment: a customer paid before the bag was dispatched. Repair: a "
                   "repair job. Refund: money sent back to a customer.")

    st.subheader("By shop")
    per = live.groupby("Shop").agg(**{
        "Received": ("Amount", "sum"), "Payments": ("Amount", "size"),
        "Unmatched": ("Amount", lambda s: s[live.loc[s.index, "Status"] == "Unmatched"].sum()),
        "Unmatched Payments": ("Status", lambda s: (s == "Unmatched").sum()),
        "Matched by Hand": ("How", lambda s: (s == "Manual").sum())})
    per.insert(2, "Matched %", ((1 - per["Unmatched"] / per["Received"]) * 100).round(1))
    per["Till Sales"] = key(per.index.to_series()).map(till.groupby(key(till["Shop"]))["Till Sales"].sum())
    per["Received less Till"] = per["Received"] - per["Till Sales"]
    with st.container(border=True):
        st.caption("Lowest match rate first. Till Sales is blank where the shop has no M-Pesa till in Odoo.")
        grid.filterable_table(per.sort_values("Matched %").reset_index(), pinned_columns=("Shop",), height=420)

# --------------------------------------------------- Sales vs Money ---
elif section == SECTIONS[1]:
    st.caption("The core check of any reconciliation: two independent records of the same money should "
               "agree. Here the tills' record of M-Pesa sales is set against the money the payment "
               "providers say arrived.")
    t = till.assign(k=key(till["Shop"])).groupby(["Date", "k"])["Till Sales"].sum()
    p = live.assign(k=key(live["Shop"])).groupby(["Date", "k"])["Amount"].sum().rename("Received")
    names = dict(zip(key(live["Shop"]), live["Shop"])) | dict(zip(key(till["Shop"]), till["Shop"]))
    both = pd.concat([t, p], axis=1).fillna(0).reset_index().rename(columns={"level_1": "k"})
    both["Shop"] = both["k"].map(names)
    both["Difference"] = both["Received"] - both["Till Sales"]
    shop_tot = both.groupby("Shop")[["Till Sales", "Received", "Difference"]].sum().sort_values("Received")

    with st.container(border=True):
        fig = go.Figure()
        fig.add_bar(y=shop_tot.index, x=shop_tot["Till Sales"], name="Till sales recorded", orientation="h",
                    marker=dict(color=theme.CATEGORICAL[0]))
        fig.add_bar(y=shop_tot.index, x=shop_tot["Received"], name="Money received", orientation="h",
                    marker=dict(color=MATCHED), text=[f"{d:+,.0f}" for d in shop_tot["Difference"]],
                    textposition="outside", cliponaxis=False)
        theme.apply_layout(fig, show_legend=True)
        fig.update_layout(title="Till sales against money received · the figure is the difference",
                          barmode="group", height=max(360, 44 * len(shop_tot) + 120),
                          xaxis=dict(tickprefix="KSh ", tickformat=",.0f"))
        theme.show(fig, width="stretch")
    st.caption("A shop with money but no till sales (Online, WhatsApp) takes payments that are never rung "
               "up as a till sale. A shop with till sales but no money (Nyeri) has no payment feed "
               "connected yet, so it cannot be reconciled here.")

    st.subheader("Day by day")
    show = st.segmented_control("Show", ["Gaps over KSh 1,000", "All days"], default="Gaps over KSh 1,000",
                                key="recon_gap_show", label_visibility="collapsed") or "All days"
    view = both if show == "All days" else both[both["Difference"].abs() > 1000]
    with st.container(border=True):
        st.caption("Below zero: the till recorded more M-Pesa sales than the money that arrived, so check for "
                   "a payment taken on another till, or a sale rung up as M-Pesa that was paid another way. "
                   "Above zero: money arrived with no till sale, usually a prepayment, repair or online order.")
        grid.filterable_table(view[["Date", "Shop", "Till Sales", "Received", "Difference"]]
                              .sort_values(["Date", "Difference"], ascending=[False, True]),
                              pinned_columns=("Date", "Shop"), height=440)

# --------------------------------------------------------- Shop Day ---
elif section == SECTIONS[2]:
    st.caption("One shop's money and sales side by side, as in Reconciliation OS: what came in, what was "
               "printed, and what still does not tie.")
    names = sorted(set(pay["Shop"]))
    pick = st.selectbox("Shop", names, index=names.index(shop) if shop in names else 0, key="recon_day_shop")
    k = pick.lower().replace(" ", "")
    inc = live[key(live["Shop"]) == k]
    sales = db.run_query(queries.RECON_SALES, {"start_date": start, "end_date": end})
    sales = sales[key(sales["Shop"]) == k]
    mpesa = sales[sales["M-Pesa"] > 0]
    done, unpaid = mpesa[mpesa["Reconciled"]], mpesa[~mpesa["Reconciled"]]
    got, opn = inc[inc["Status"] == "Matched"], inc[inc["Status"] == "Unmatched"]
    share = done["M-Pesa"].sum() / mpesa["M-Pesa"].sum() if len(mpesa) else 0
    _kpis([
        ("Reconciled", f"{share:.0%}", f"{len(done):,} of {len(mpesa):,} M-Pesa sales",
         "Share of the shop's M-Pesa sales (by value) that have their money matched."),
        ("Payments Matched", f"{len(got):,}", ksh(got["Amount"].sum()), "Incoming payments tied to something."),
        ("Payments Open", f"{len(opn):,}", ksh(opn["Amount"].sum()), "Incoming payments with nothing behind them."),
        ("Sales Without Money", f"{len(unpaid):,}", ksh(unpaid["M-Pesa"].sum()),
         "Printed as paid by M-Pesa but no payment matched yet: unpaid, or paid on another till."),
    ])
    _kpis([
        ("Money In", ksh(inc["Amount"].sum()), f"{len(inc):,} payments", "Mobile money received."),
        ("Sales Printed", ksh(sales["Total"].sum()), f"{len(sales):,} sales", "Every receipt printed."),
        ("Card (PDQ)", ksh(sales["Card (PDQ)"].sum()), f"{(sales['Card (PDQ)'] > 0).sum():,} card sales",
         "Paid by card machine; settles through the bank, not M-Pesa."),
        ("Deliveries", ksh(sales["Delivery"].sum()), f"{(sales['Delivery'] > 0).sum():,} customer-paid",
         "Delivery fees paid by the customer."),
    ])
    t_in, t_sales, t_card, t_del = st.tabs([f"Incoming payments ({len(inc):,})", f"Printed sales ({len(sales):,})",
                                            "Card (PDQ)", "Deliveries"])
    with t_in:
        a, b = st.columns([3, 2])
        kinds = ["All", "Unmatched", "Sale", "Prepayment", "Repair", "Refund"]
        kind = a.pills("Show", kinds, default="All", key="recon_day_kind", label_visibility="collapsed") or "All"
        find = b.text_input("Search", placeholder="Search name, code or receipt", key="recon_day_find",
                            label_visibility="collapsed")
        view = inc if kind == "All" else opn if kind == "Unmatched" else inc[inc["Matched To"] == kind]
        if find:
            hay = view[["Payer", "Code", "Matched Ref"]].fillna("").astype(str).agg(" ".join, axis=1)
            view = view[hay.str.contains(find, case=False, regex=False)]
        grid.filterable_table(view[["Date", "Time", "Amount", "Payer", "Code", "Status", "Matched To", "Matched Ref",
                                    "How", "Reason"]], pinned_columns=("Time",), height=460)
    with t_sales:
        only = st.pills("Show", ["All", "Reconciled", "Not reconciled"], default="All", key="recon_day_sales",
                        label_visibility="collapsed") or "All"
        view = sales if only == "All" else sales[sales["Reconciled"] == (only == "Reconciled")]
        grid.filterable_table(view.drop(columns="Shop"), pinned_columns=("Receipt",), height=460)
    with t_card:
        grid.filterable_table(sales[sales["Card (PDQ)"] > 0][["Date", "Time", "Receipt", "Customer", "Total",
                                                               "Card (PDQ)"]], height=420)
    with t_del:
        grid.filterable_table(sales[sales["Delivery"] > 0][["Date", "Time", "Receipt", "Customer", "Total",
                                                             "Delivery"]], height=420)

# ------------------------------------------------------- Open Items ---
elif section == SECTIONS[3]:
    if open_all.empty:
        st.success("Nothing is open. Every payment received has been matched.")
        st.stop()
    st.caption("Every payment still unmatched, whatever the period above. Work these oldest first.")
    days = open_all["Days Open"]
    age = pd.cut(days, [-1] + [edge for _, edge in AGES], labels=[name for name, _ in AGES], right=False)
    aged = open_all.groupby(age, observed=False)["Amount"].agg(["sum", "size"])
    a, b = st.columns(2)
    with a.container(border=True):
        _bars(aged.index, aged["sum"], "How long payments have been open", AGE_COLOURS,
              [f"{ksh(v)} · {n:,}" for v, n in zip(aged["sum"], aged["size"])])
    why = open_all.groupby("Reason")["Amount"].agg(["sum", "size"]).sort_values("sum", ascending=False)
    with b.container(border=True):
        _bars(why.index, why["sum"], "Why they are open", theme.CATEGORICAL[5],
              [f"{ksh(v)} · {n:,}" for v, n in zip(why["sum"], why["size"])])
    st.caption("Till not linked to a shop: the payment came to a till (often Online or Website) that Odoo cannot "
               "tie to a shop, so it never looked for a sale. No sale for this amount: nothing rung up matches; "
               "often a sale not yet printed or a wrong amount. Several sales fit: Odoo found more than one sale "
               "of that amount and needs a person to pick.")

    with st.container(border=True):
        st.markdown("**Open items, oldest first**")
        grid.filterable_table(open_all.sort_values("Days Open", ascending=False)
                              [["Date", "Time", "Shop", "Provider", "Amount", "Payer", "Code", "Reason",
                                "Days Open", "Note"]],
                              pinned_columns=("Date", "Shop"), height=480)
    st.download_button("Download open items (CSV)", open_all.to_csv(index=False).encode(), "open_items.csv",
                       "text/csv")

# -------------------------------------------------- Manual Matches ---
elif section == SECTIONS[4]:
    man = db.run_query(queries.RECON_MANUAL, {"start_date": start, "end_date": end})
    if shop != "All shops":
        man = man[man["Shop"] == shop]
    # Odoo keeps only the last person to touch a payment; OdooBot there means the system changed it afterwards.
    man["Matched By"] = man["Matched By"].replace("OdooBot", "Not recorded (system changed it later)")
    st.caption("Payments finance matched by hand in Reconciliation OS, by the day they were matched. "
               "These are the ones Odoo could not tie on its own. Odoo keeps only the last person to change a "
               "payment, so the date and name are of that last change.")
    if man.empty:
        st.info("No manual matches in this period.")
        st.stop()
    _kpis([
        ("Manual Matches", f"{len(man):,}", ksh(man["Amount"].sum()), "Payments matched by a person."),
        ("Done By", f"{man['Matched By'].nunique():,}", ", ".join(man["Matched By"].value_counts().index[:2]),
         "People who made the matches."),
        ("Typical Time to Match", f"{man['Hours to Match'].median():.0f} hours", "from payment to match",
         "Half the manual matches were done faster than this."),
        ("Matched to Prepayments", f"{(man['Matched To'] == 'Prepayment').sum():,}",
         f"{(man['Matched To'] == 'Sale').sum():,} to sales", "What the hand matches were tied to."),
    ])
    a, b = st.columns(2)
    with a.container(border=True):
        per_day = man.pivot_table(index="Matched On", columns="Matched By", values="Amount", aggfunc="size",
                                  fill_value=0)
        fig = go.Figure([go.Bar(x=per_day.index, y=per_day[c], name=c, marker=dict(color=theme.CATEGORICAL[i % 8]))
                         for i, c in enumerate(per_day.columns)])
        theme.apply_layout(fig, show_legend=True)
        fig.update_layout(title="Manual matches each day, by person", barmode="stack", height=340)
        theme.show(fig, width="stretch")
    with b.container(border=True):
        by_shop = man.groupby("Shop")["Amount"].agg(["size", "sum"]).sort_values("size", ascending=False)
        _bars(by_shop.index, by_shop["size"], "Manual matches by shop", theme.CATEGORICAL[6],
              [f"{n:,} · {ksh(v)}" for n, v in zip(by_shop["size"], by_shop["sum"])],
              height=max(300, 30 * len(by_shop) + 100))
    st.caption("A shop with many manual matches usually has customers paying in odd ways (split payments, "
               "another person's phone, a bank) or receipts printed late. Training there saves finance time.")
    with st.container(border=True):
        st.markdown("**History, latest first**")
        grid.filterable_table(man, pinned_columns=("Matched On",), height=480)
    st.download_button("Download manual matches (CSV)", man.to_csv(index=False).encode(), "manual_matches.csv",
                       "text/csv")

# ----------------------------------------------------- How it works ---
else:
    st.markdown("""
#### What reconciliation means
Reconciling is checking that **two independent records of the same money agree**, and explaining every
difference. Here the two records are:

1. **The tills** — what each shop rang up as paid by M-Pesa (the *Till No.* payment in Odoo POS).
2. **The payment providers** — SasaPay, KopoKopo and Little Pay tell Odoo the moment a customer pays.

If both agree, the money in the bank is what the shops say they sold. If not, money is missing, sitting in
the wrong place, or a sale was recorded wrongly.

#### How Odoo's Reconciliation OS does it
- A customer pays the shop's till. The provider sends the payment to Odoo within seconds.
- Odoo looks for an open sale **at that shop, for that amount, around that time**, and checks the payer's
  name or phone against the customer. If one sale fits, it is **matched automatically** and the M-Pesa code
  is stamped on the receipt.
- If two payments add up to one sale, Odoo matches them together (a **split payment**).
- If nothing fits, or several sales fit, the payment stays **unmatched** and finance matches it by hand in
  Reconciliation OS.
- Money for a bag paid before dispatch is matched to a **prepayment**; money for a repair to a **repair**;
  money sent back to a customer is a **refund**.

#### Reading the numbers
| Measure | What it tells you | Healthy |
|---|---|---|
| Match rate | Share of money received that is explained | 95% and up |
| Matched automatically | How much Odoo handles without people | Rising over time |
| Unmatched | Money not yet explained | Small and young |
| Open over 7 days | Old, hard-to-trace money | Close to zero |
| Received less till sales | Whether the two records agree | Near zero for each shop |

**Why aging matters:** a payment open for a day is usually a receipt not printed yet. One open for a month
is often a lost sale record, a payment on the wrong till, or a refund nobody logged, and the longer it waits
the harder it is to trace.
""")

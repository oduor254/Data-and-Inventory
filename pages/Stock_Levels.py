"""Stock Levels — what the shops hold now (Shop Stocks), what they will
need: top sellers, the stock report and min/max levels against the targets
(Stock Prediction & Movement), and what the warehouse did and still owes:
transfers, shoot lists, complimentary, corporate and employee orders
(Warehouse/Store)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from lib import auth, charts, colors, db, filters, grid, queries, theme
from lib import stock_flow as sf
from lib import stock_planning as sp

st.set_page_config(page_title=auth.page_title("Stock Levels"), page_icon="📦", layout="wide")

auth.require_login()

st.title("📦 Stock Levels")
st.caption("Live stock by location and product, what the shops will need, and the warehouse's "
           "events — straight from Postgres. Stock is the current state, sales are the last 90 days.")

connected, detail = db.check_connection()
if not connected:
    st.error(f"Could not connect to Postgres: {detail}", icon="🚫")
    st.stop()

_, col_refresh = st.columns([3, 1])
with col_refresh:
    db.refresh_button(key="stock_refresh")


def _section(options: list[str], key: str) -> str:
    """Only the chosen section runs (st.tabs would run them all)."""
    choice = st.segmented_control("Section", options, default=options[0], key=key,
                                  label_visibility="collapsed")
    return choice if choice in options else options[0]


def _kpis(items: list[tuple]) -> None:
    """(label, value, note[, description]) per tile; the description is a plain-words line under it."""
    for col, (label, value, note, *about) in zip(st.columns(len(items)), items):
        with col.container(border=True):
            st.metric(label, value, note, delta_color="off")
            if about:
                st.caption(about[0])


# ----------------------------------------------------------- Shop Stocks ---

# CBD and VLD are the warehouses; every other location is a shop.
WAREHOUSES = ("CBD/Stock", "VLD/Stock")
WAREHOUSE, SHOP = "Warehouse", "Shop"
TYPE_COLORS = {WAREHOUSE: theme.CATEGORICAL[0], SHOP: theme.CATEGORICAL[1]}

@st.fragment()
def render_shop_stock() -> None:
    df = db.run_query(queries.STOCK_LEVELS)

    if df.empty:
        st.info("No stock on hand right now.")
        return

    df.insert(1, "Type", df["Location"].str.startswith(WAREHOUSES).map({True: WAREHOUSE, False: SHOP}))
    units = df.groupby("Type")["Quantity"].sum().reindex([WAREHOUSE, SHOP], fill_value=0)
    places = df.groupby("Type")["Location"].nunique().reindex([WAREHOUSE, SHOP], fill_value=0)
    _kpis([
        ("Total Units in Stock", f"{df['Quantity'].sum():,.0f}", None),
        ("Warehouse Stock", f"{units[WAREHOUSE]:,.0f}", "CBD and VLD"),
        ("Shop Stock", f"{units[SHOP]:,.0f}", f"{places[SHOP]:,} shops"),
        ("Products Tracked", f"{df['Product'].nunique():,}", None),
    ])
    st.caption(f"Last updated {datetime.now().strftime('%H:%M:%S')}")

    views = {"All": [WAREHOUSE, SHOP], "🏭 Warehouses": [WAREHOUSE], "🏪 Shops": [SHOP]}
    view = st.segmented_control("Show", list(views), default="All", key="stock_type_view",
                                label_visibility="collapsed") or "All"
    df = df[df["Type"].isin(views[view])]
    if df.empty:
        st.info("No stock on hand there right now.")
        return
    by_location = df.groupby(["Location", "Type"], as_index=False)["Quantity"].sum()

    with st.container(border=True):
        ranked = by_location.sort_values("Quantity", ascending=True)
        fig = go.Figure()
        fig.add_bar(
            y=ranked["Location"], x=ranked["Quantity"], orientation="h",
            marker=dict(color=ranked["Type"].map(TYPE_COLORS).tolist(), cornerradius=4),
            customdata=ranked["Type"], hovertemplate="%{y} (%{customdata}): %{x:,.0f}<extra></extra>",
        )
        theme.apply_layout(fig, show_legend=False)
        fig.update_layout(title="Stock by Location — warehouses and shops in different colours",
                          height=max(360, 28 * len(ranked)))
        theme.show(fig, width="stretch")

    locations = sorted(df["Location"].unique())
    selected_location = st.selectbox("Location", ["All Locations"] + locations, key="stock_location_filter")
    filtered = df if selected_location == "All Locations" else df[df["Location"] == selected_location]

    with st.container(border=True):
        top_products = (
            filtered.groupby("Product", as_index=False)["Quantity"]
            .sum()
            .nlargest(15, "Quantity")
            .sort_values("Quantity", ascending=True)
        )
        fig = go.Figure()
        fig.add_bar(
            y=top_products["Product"], x=top_products["Quantity"], orientation="h",
            marker=dict(color=theme.CATEGORICAL[0], cornerradius=4),
        )
        theme.apply_layout(fig, show_legend=False)
        fig.update_layout(
            title=f"Top Products in Stock — {selected_location}",
            height=max(360, 28 * len(top_products)),
        )
        theme.show(fig, width="stretch")

    with st.container(border=True):
        st.caption("Click a column header's filter icon to search or narrow that column.")
        grid.filterable_table(filtered)

    st.subheader("Cumulative Stock by Product")
    st.caption("Every location and color variant combined into one product — e.g. Ace Black TT + Ace Grey + Ace Cracked all count as \"Ace\" — highest quantity first.")

    with st.container(border=True):
        cumulative = df.copy()
        cumulative["Product"] = cumulative["Product"].map(colors.strip_color)
        cumulative = (
            cumulative.groupby("Product", as_index=False)["Quantity"]
            .sum()
            .sort_values("Quantity", ascending=False)
        )
        grid.filterable_table(cumulative)

    st.subheader("Stock by Product & Color")
    st.caption("Every color variant, every location combined — each product's colors followed by a TOTAL row before the next product.")

    with st.container(border=True):
        per_color = df.groupby("Product", as_index=False)["Quantity"].sum()
        per_color = per_color[per_color["Quantity"] > 0]
        per_color["Family"] = per_color["Product"].map(colors.strip_color)

        blocks = []
        for family in sorted(per_color["Family"].unique()):
            group = per_color.loc[per_color["Family"] == family, ["Product", "Quantity"]]
            blocks.append(group.sort_values("Quantity", ascending=False))
            blocks.append(pd.DataFrame([{"Product": f"{family} TOTAL", "Quantity": group["Quantity"].sum()}]))
        by_color = pd.concat(blocks, ignore_index=True)
        grid.filterable_table(by_color)

    st.subheader("Stock by Base Product")
    st.caption("Color variants rolled up into one product — e.g. Ace Black TT + Ace Grey + Ace Cracked all count as \"Ace\".")

    with st.container(border=True):
        by_base = filtered.copy()
        by_base["Product"] = by_base["Product"].map(colors.strip_color)
        by_base = by_base.groupby(["Location", "Product"], as_index=False)["Quantity"].sum()
        grid.filterable_table(by_base)


# ---------------------------------------- Stock Prediction & Movement ---

STATUS_COLORS = {
    sp.OUT: theme.CATEGORICAL[7],       # red
    sp.BELOW: theme.CATEGORICAL[5],     # orange
    sp.OK: theme.CATEGORICAL[1],        # green
    sp.ABOVE: theme.CATEGORICAL[0],     # blue
    sp.SLOW: theme.CATEGORICAL[3],      # yellow
    sp.IDLE: theme.OTHER,
}
VIEW_BAG = "Bag (colours combined)"
VIEW_SKU = "SKU (bag + colour)"


def _load():
    position = db.run_query(queries.STOCK_POSITION)
    demand = db.run_query(queries.STOCK_DEMAND)
    targets = db.run_query(queries.STOCK_TARGETS)
    cal = sp.Calendar.for_today()
    shops = sorted(position.loc[position["Bucket"] == "Shop", "Location"].unique())
    demand = demand[demand["Location"].isin(shops)]
    return position, demand, sp.targets_by_shop(targets, cal), cal, shops


def _status_by_shop(df: pd.DataFrame, title: str) -> go.Figure:
    pivot = (df.pivot_table(index="Location", columns="Status", values="Bag",
                            aggfunc="count", fill_value=0)
               .reindex(columns=[s for s in sp.STATUS_ORDER if s != sp.IDLE], fill_value=0))
    pivot = pivot.loc[pivot.sum(axis=1).sort_values().index]
    fig = go.Figure()
    for status in pivot.columns:
        fig.add_bar(y=pivot.index, x=pivot[status], orientation="h", name=status,
                    marker=dict(color=STATUS_COLORS[status],
                                line=dict(color=theme.CHART_SURFACE, width=1)),
                    hovertemplate=f"<b>%{{y}}</b><br>{status}: <b>%{{x:,.0f}}</b><extra></extra>")
    theme.apply_layout(fig, show_legend=True)
    fig.update_layout(title=title, barmode="stack", hovermode="closest",
                      legend_traceorder="normal", height=max(380, 28 * len(pivot) + 100))
    return fig


@st.fragment()
def render_prediction() -> None:
    view = _section(["🏆 Top Sellers", "📋 Stock Overview", "🔄 Stock Movement", "📏 Min & Max Levels"],
                    "plan_section")
    if view == "🔄 Stock Movement":
        _stock_movement()
        return
    position, demand, targets, cal, shops = _load()
    if demand.empty:
        st.info("No bag sales in the last 90 days to plan from.")
        return
    if view == "🏆 Top Sellers":
        _top_sellers(position, demand, shops)
        return

    c1, c2 = st.columns([2, 2])
    basis = c1.radio(
        "Plan demand on", [sp.TARGET_BASIS, sp.TREND_BASIS], horizontal=True, key="plan_basis",
        help="Targets: each shop's monthly bag target, split across its bags by their share of "
             "its last 90 days of sales. Sales trend: the 90-day moving average carried forward.")
    level = c2.radio("Show by", [VIEW_BAG, VIEW_SKU], horizontal=True, key="plan_view")
    base = sp.shop_sku(position, demand, shops)
    planned_sku = sp.plan(base, targets, cal, basis)

    if not targets["Next Target Set"].all():
        st.caption(f"Next month's bag targets ({cal.next_month:%B %Y}) are not set in Odoo yet, "
                   f"so {cal.month_start:%B}'s are used for next month until they are.")

    if view == "📋 Stock Overview":
        _stock_report(planned_sku, position, cal, basis, level)
    else:
        _min_max(base, planned_sku, targets, cal, basis, level)


def _top_sellers(position: pd.DataFrame, demand: pd.DataFrame, shops: list[str]) -> None:
    c1, c2, c3 = st.columns(3)
    period = c1.selectbox("Period", list(sp.PERIOD_COLUMNS), key="top_period")
    level = c2.selectbox("Show by", [VIEW_BAG, VIEW_SKU], key="top_level")
    shop = c3.selectbox("Location", ["All locations"] + shops, key="top_location")
    by = "Bag" if level == VIEW_BAG else "SKU"
    label = period.lower()
    sold = demand
    if period == sp.CUSTOM_PERIOD:
        today = date.today()
        picked = st.date_input("Custom range", value=(today - timedelta(days=13), today),
                               max_value=today, key="top_custom")
        if not (isinstance(picked, tuple) and len(picked) == 2):
            st.info("Pick the last day of the range.")
            return
        sold = db.run_query(queries.STOCK_SOLD_RANGE,
                            {"start_date": picked[0], "end_date": picked[1]})
        sold = sold[sold["Location"].isin(shops)]
        label = f"{picked[0]:%d %b} – {picked[1]:%d %b %Y}"

    scope = sold if shop == "All locations" else sold[sold["Location"] == shop]
    rate_scope = demand if shop == "All locations" else demand[demand["Location"] == shop]
    ranked = sp.top_sellers(scope, period, by)
    if ranked.empty:
        st.info("No bags sold in this period.")
        return

    pos = position.assign(Bag=position["SKU"].map(sp.family))
    held = pos[pos["Bucket"].isin(sp.SHOP_BUCKETS)]
    if shop != "All locations":
        held = held[held["Location"] == shop]
    on_hand = held.groupby(by)["Qty"].sum()
    in_wh = pos[pos["Bucket"] == "Warehouse"].groupby(by)["Qty"].sum()
    rate = (rate_scope.assign(Bag=rate_scope["SKU"].map(sp.family)).groupby(by)["Sold 90d"].sum()
            / sp.WINDOW_DAYS)
    ranked["On Hand at Shops"] = ranked[by].map(on_hand).fillna(0).clip(lower=0)
    ranked["In Warehouse"] = ranked[by].map(in_wh).fillna(0).clip(lower=0)
    ranked["Daily Rate (90d)"] = ranked[by].map(rate).fillna(0).round(1)
    ranked["Days of Cover"] = (ranked["On Hand at Shops"]
                               / ranked["Daily Rate (90d)"].where(ranked["Daily Rate (90d)"] > 0)
                               ).round(0)

    n80 = int((ranked["Cumulative %"] < 80).sum()) + 1
    top = lambda n: ranked["Share %"].head(n).sum()
    _kpis([
        ("Bags Sold", f"{ranked['Bags Sold'].sum():,.0f}", label),
        ("Top 5 Share", f"{top(5):.1f}%", "of bags sold"),
        ("Top 10 Share", f"{top(10):.1f}%", "of bags sold"),
        ("Top 20 Share", f"{top(20):.1f}%", "of bags sold"),
        ("Make Up 80% of Sales", f"{min(n80, len(ranked)):,}",
         f"of {len(ranked):,} {'bags' if by == 'Bag' else 'SKUs'} sold"),
    ])

    head = ranked.head(25)
    with st.container(border=True):
        fig = go.Figure()
        fig.add_bar(x=head[by], y=head["Share %"], name="Share of bags sold",
                    marker=dict(color=theme.sequential_colors(len(head))[::-1], cornerradius=4),
                    customdata=head[["Bags Sold"]],
                    hovertemplate="<b>%{x}</b><br>%{y:.1f}% · %{customdata[0]:,.0f} bags"
                                  "<extra></extra>")
        fig.add_scatter(x=head[by], y=head["Cumulative %"], name="Running share", yaxis="y2",
                        mode="lines+markers", line=dict(color=theme.CATEGORICAL[5], width=2),
                        hovertemplate="Top %{x}: <b>%{y:.1f}%</b> of bags sold<extra></extra>")
        theme.apply_layout(fig, show_legend=True)
        fig.update_layout(title=f"Share of Bags Sold — Top 25, {label} · {shop}",
                          height=440, hovermode="closest",
                          yaxis=dict(title="Share %", ticksuffix="%"),
                          yaxis2=dict(overlaying="y", side="right", range=[0, 105],
                                      ticksuffix="%", showgrid=False))
        fig.update_xaxes(tickangle=-40)
        theme.show(fig)
    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        data = charts.fold_other(ranked[by], ranked["Bags Sold"], max_named=10)
        charts.share_chart(data, title="Top 10 Against the Rest", key="top_share_kind",
                           unit="bags", default="Doughnut")
    with c2, st.container(border=True):
        cats = scope.groupby("Category")[sp.PERIOD_COLUMNS[period]].sum()
        data = charts.fold_other(cats.index.str.replace("Bags / ", ""), cats.values)
        charts.share_chart(data, title="Share by Category", key="top_cat_kind", unit="bags",
                           default="Bar")
    with st.container(border=True):
        st.caption("Every bag ranked by its share of bags sold, with the stock behind it. Days of "
                   "Cover is how long the shops' stock lasts at the 90-day average rate.")
        grid.filterable_table(ranked, pinned_columns=(by,), height=460)


def _stock_report(planned: pd.DataFrame, position: pd.DataFrame, cal: sp.Calendar,
                  basis: str, level: str) -> None:
    by = "Bag" if level == VIEW_BAG else "SKU"
    report = sp.network_report(planned, position, by=by)
    buckets = position.groupby("Bucket")["Qty"].sum()

    _kpis([
        ("At Shops", f"{max(buckets.get('Shop', 0), 0):,.0f}",
         f"+ {buckets.get('Transit', 0):,.0f} in transit"),
        ("Ready in Warehouses", f"{buckets.get('Warehouse', 0):,.0f}", "Validation + CBD"),
        ("In Production", f"{buckets.get('Production', 0):,.0f}", "cut, being made up"),
        ("Short Before Month End", f"{report['Short This Month'].sum():,.0f}",
         f"shop stock runs out before {cal.month_end:%d %b}"),
        (f"Needed for {cal.next_month:%B}", f"{report['Deficit Next Month'].sum():,.0f}",
         "to send to shops"),
        ("Still to Make", f"{report['To Make'].sum():,.0f}", "after warehouse and production"),
    ])
    st.caption(
        f"{cal.days_left} days left in {cal.month_start:%B}. Demand on the **{basis}** basis. "
        "**Need Rest of Month** is what the shops are expected to sell by month end; "
        "**Short This Month** is how far their stock falls short of it; **Need Next Month** and "
        "**Deficit Next Month** are next month's demand and what must reach the shops for it. "
        "That is met first from the warehouses (**From Warehouse**), then from bags being made "
        "up (**From Production**); the rest is **To Make**. Hilton, KTDA, Hazina, Starmall and "
        "the Website are restocked from the CBD and Validation warehouses daily, so their own "
        "shelves read low.")

    statuses = ["All"] + sorted(report["Status"].unique())
    c1, c2 = st.columns(2)
    status = c1.selectbox("Status", statuses, key="report_status")
    cat = c2.selectbox("Category", ["All categories"] + sorted(report["Category"].dropna().unique()),
                       key="report_category")
    shown = report if status == "All" else report[report["Status"] == status]
    shown = shown if cat == "All categories" else shown[shown["Category"] == cat]

    top = shown[(shown["Short This Month"] + shown["Deficit Next Month"]) > 0].nlargest(
        15, "Deficit Next Month").sort_values("Deficit Next Month")
    if not top.empty:
        with st.container(border=True):
            fig = go.Figure()
            for col, color in (("From Warehouse", theme.CATEGORICAL[1]),
                               ("From Production", theme.CATEGORICAL[3]),
                               ("To Make", theme.CATEGORICAL[7])):
                fig.add_bar(y=top[by], x=top[col], orientation="h", name=col,
                            marker=dict(color=color, line=dict(color=theme.CHART_SURFACE, width=1)),
                            hovertemplate=f"<b>%{{y}}</b><br>{col}: <b>%{{x:,.0f}}</b><extra></extra>")
            theme.apply_layout(fig, show_legend=True)
            fig.update_layout(title=f"Biggest Needs for {cal.next_month:%B} and How They Are Met",
                              barmode="stack", hovermode="closest", legend_traceorder="normal",
                              height=max(380, 28 * len(top) + 100))
            theme.show(fig)

    with st.container(border=True):
        st.caption("What we have, what we need and what is missing, network-wide.")
        cols = [by, "Category", "Status", "Sold 90d", "Daily Rate", "In Shops", "In Transit",
                "Shops Stocking", "Shops Out", "In Warehouse", "In Production",
                "Need Rest of Month", "Short This Month", "Need Next Month",
                "Deficit Next Month", "From Warehouse", "From Production", "To Make"]
        grid.filterable_table(shown[cols].sort_values(["To Make", "Deficit Next Month"],
                                                      ascending=False),
                              pinned_columns=(by,), height=480)

    st.subheader("Missing at Shops")
    planned_view = planned if by == "SKU" else sp.by_bag(planned).merge(
        planned.groupby(["Location", "Bag"], as_index=False)[
            ["Need Rest of Month", "Expected Month-End", "Need Next Month",
             "Deficit Next Month", "Short This Month"]].sum(), on=["Location", "Bag"])
    in_wh = position[position["Bucket"] == "Warehouse"].assign(
        Bag=lambda f: f["SKU"].map(sp.family)).groupby(by)["Qty"].sum()
    missing = planned_view[(planned_view["On Hand"] <= 0)
                           & (planned_view["Sold 90d"] >= sp.ACTIVE_MIN_SOLD)].copy()
    missing["In Warehouse"] = missing[by].map(in_wh).fillna(0).clip(lower=0)
    missing["Daily Rate"] = missing["Daily Rate"].round(2)
    st.caption(f"{len(missing):,} {'bags' if by == 'Bag' else 'SKUs'} that sell at a shop "
               f"({sp.ACTIVE_MIN_SOLD}+ in 90 days) with none there or on the way. In Warehouse "
               "shows whether it can be sent now.")
    with st.container(border=True):
        shop = st.selectbox("Location", ["All locations"] + sorted(missing["Location"].unique()),
                            key="missing_location")
        m = missing if shop == "All locations" else missing[missing["Location"] == shop]
        grid.filterable_table(
            m[["Location", by, "Category", "Sold 90d", "Daily Rate", "Last Sold", "In Warehouse",
               "Need Next Month"]].sort_values("Sold 90d", ascending=False),
            pinned_columns=("Location",), height=380)

    st.subheader(f"Deficits for {cal.next_month:%B} by Shop")
    with st.container(border=True):
        shop = st.selectbox("Location", ["All locations"] + sorted(planned_view["Location"].unique()),
                            key="deficit_location")
        d = planned_view[planned_view["Deficit Next Month"] > 0]
        d = d if shop == "All locations" else d[d["Location"] == shop]
        st.caption("What each shop must receive before next month starts: next month's need "
                   "less the stock it is expected to have left at month end.")
        grid.filterable_table(
            d[["Location", by, "Category", "On Hand", "Need Rest of Month", "Expected Month-End",
               "Need Next Month", "Deficit Next Month"]].sort_values(
                ["Location", "Deficit Next Month"], ascending=[True, False]),
            pinned_columns=("Location",), height=420)


def _stock_movement() -> None:
    with st.spinner("Reading stock moves…"):
        daily, live = sf.load()
    c1, c2 = st.columns([3, 2])
    grain = c1.segmented_control("History by", list(sf.GRAINS), default="Weekly", key="flow_grain")
    grain = grain if grain in sf.GRAINS else "Weekly"
    outlets = live.sort_values("Outlet")
    outlet = c2.selectbox("Outlet", ["All outlets"] + outlets["Outlet"].tolist(), key="flow_outlet")
    codes = None if outlet == "All outlets" else outlets.loc[outlets["Outlet"] == outlet, "Code"].tolist()
    hist = sf.history(daily, live, grain, codes)

    st.subheader(f"Stock History — {outlet}")
    st.caption(f"{grain} bags in and out{' (Sunday to Saturday)' if grain == 'Weekly' else ''}, "
               "newest first; the current period runs to today. Click a row to break it down "
               "by outlet below. Adjustments are stock-count corrections: added, removed and the net.")
    with st.container(border=True):
        picked = st.dataframe(
            hist.drop(columns=["Start", "End"]), hide_index=True, width="stretch", height=420,
            on_select="rerun", selection_mode="single-row", key=f"flow_hist_{grain}_{outlet}",
            column_config={
                **{c: st.column_config.NumberColumn(c, format="localized")
                   for c in ["Opening", "Received", "Sold", "Transferred Out", "Adj Added",
                             "Adj Removed", "Adjustments", "Closing"]},
                "Sell-through %": st.column_config.NumberColumn("Sell-through", format="%.1f%%"),
                "Adjustments": st.column_config.NumberColumn("Net Adjustments", format="%+d"),
            })
    rows = picked.selection.rows if picked else []
    sel = hist.iloc[rows[0] if rows else 0]
    start, end = sel["Start"], sel["End"]

    flows = sf.flows(daily, live, start, end)
    scope = flows if codes is None else flows[flows["Code"].isin(codes)]
    sold, stocked = scope["Sold"].sum(), scope["Opening"].sum() + scope["Received"].sum()
    st.subheader(f"Breakdown — {sel['Period']}")
    _kpis([
        ("Opening Stock", f"{scope['Opening'].sum():,.0f}", f"on {start:%d %b}"),
        ("Received", f"{scope['Received'].sum():,.0f}", "from other stores"),
        ("Sold", f"{sold:,.0f}",
         f"{sold / stocked * 100:.1f}% sell-through" if stocked > 0 else None),
        ("Transferred Out", f"{scope['Transferred Out'].sum():,.0f}", "to other stores"),
        ("Stock Adjustments", f"{scope['Adjustments'].sum():+,.0f}",
         f"+{scope['Adj Added'].sum():,.0f} / −{scope['Adj Removed'].sum():,.0f}"),
        ("Closing Stock", f"{scope['Closing'].sum():,.0f}", f"on {end:%d %b}"),
    ])
    st.html(sf.table_html(flows, start, end), unsafe_allow_javascript=True)

    with st.expander("How these numbers are worked out"):
        st.markdown(
            "Every row adds up: **Opening + Received − Sold − Transferred out ± Adjustments = "
            "Closing**. All from Odoo's completed stock moves for bag products, at each outlet's "
            "stock locations. CBD Stocks is the hub: it receives from FINWH and supplies the "
            "Website, KTDA and the other shops, so most of its stock leaves as transfers.\n\n"
            "- **Opening stock**: bags on hand at the start date, worked back from today's stock "
            "by undoing every stock move since then.\n"
            "- **Received**: bags booked in from another store: FINWH dispatches (via Goods in "
            "Transit), the CBD store, and shop-to-shop transfers.\n"
            "- **Sold**: bags out to customers (POS and delivery orders) less customer returns. "
            "Sell-through = sold ÷ (opening + received).\n"
            "- **Transferred out**: bags sent to another store (other shops, rejects, workshop, "
            "warehouse).\n"
            "- **Stock adjustments**: stock-count corrections, added minus removed.\n"
            "- **In transit** and **current stock** are live, as of now. When the range ends "
            "today, closing stock equals current stock; for a past range, the difference is what "
            "moved after the end date.")


def _min_max(base: pd.DataFrame, planned_sku: pd.DataFrame, targets: pd.DataFrame,
             cal: sp.Calendar, basis: str, level: str) -> None:
    st.subheader("Preparedness Against Targets")
    prep = sp.preparedness(planned_sku, targets, cal)
    total_left = prep["Target Left"].sum()
    total_next = prep["Target Next Month"].sum()
    _kpis([
        (f"Target Left in {cal.month_start:%B}", f"{total_left:,.0f}",
         f"{prep['Sold MTD'].sum():,.0f} sold of {prep['Target This Month'].sum():,.0f}"),
        ("Stock at Shops", f"{prep['On Hand'].sum():,.0f}", "on shelves and on the way"),
        ("Ready This Month", f"{prep['On Hand'].sum() / total_left * 100:.0f}%" if total_left else "—",
         "of the target still to sell"),
        (f"Ready for {cal.next_month:%B}",
         f"{prep['Expected Month-End'].sum() / total_next * 100:.0f}%" if total_next else "—",
         f"of {total_next:,.0f} bags, from stock left at month end"),
    ])
    with st.container(border=True):
        order = prep.sort_values("Ready This Month %")
        fig = go.Figure()
        fig.add_bar(y=order["Location"], x=order["Ready This Month %"], orientation="h",
                    name=f"{cal.month_start:%B}", marker=dict(color=theme.CATEGORICAL[0]),
                    hovertemplate="<b>%{y}</b><br>This month: %{x:.0f}%<extra></extra>")
        fig.add_bar(y=order["Location"], x=order["Ready Next Month %"], orientation="h",
                    name=f"{cal.next_month:%B}", marker=dict(color=theme.CATEGORICAL[2]),
                    hovertemplate="<b>%{y}</b><br>Next month: %{x:.0f}%<extra></extra>")
        fig.add_vline(x=100, line=dict(color=theme.TEXT_SECONDARY, dash="dash"))
        theme.apply_layout(fig, show_legend=True)
        fig.update_layout(title="How Much of the Target the Stock Covers", barmode="group",
                          hovermode="closest", height=max(420, 36 * len(order) + 100))
        fig.update_xaxes(ticksuffix="%")
        theme.show(fig)
        st.caption(f"This month: stock on hand against the bags still to sell to hit the target. "
                   f"Next month: stock expected to be left at month end (demand on the {basis} "
                   "basis) against next month's target. 100% means fully stocked; restocking "
                   "between now and then adds to it.")
        grid.filterable_table(
            prep[["Location", "Target This Month", "Sold MTD", "Target Left", "On Hand",
                  "Ready This Month %", "Short This Month", "Expected Month-End",
                  "Target Next Month", "Ready Next Month %", "Deficit Next Month"]]
            .sort_values("Ready This Month %"),
            pinned_columns=("Location",), height=420)

    st.subheader("Minimum and Maximum Stock Levels")
    c1, c2, c3 = st.columns(3)
    min_days = c1.number_input("Minimum — days of cover", 1, 60, 7, key="min_days",
                               help="Enough to last until the next dispatch reaches the shop.")
    max_days = c2.number_input("Maximum — days of cover", 2, 120, 30, key="max_days",
                               help="The most worth holding before it is better sent elsewhere.")
    if max_days <= min_days:
        st.warning("The maximum must be more days than the minimum.")
        return
    shop = c3.selectbox("Location", ["All locations"] + sorted(base["Location"].unique()),
                        key="minmax_location")
    rows = base if level == VIEW_SKU else sp.by_bag(base)
    levels = sp.min_max(rows, int(min_days), int(max_days))
    scope = levels if shop == "All locations" else levels[levels["Location"] == shop]

    counts = scope["Status"].value_counts()
    _kpis([
        (sp.OUT, f"{counts.get(sp.OUT, 0):,}", "selling lines with none on hand"),
        (sp.BELOW, f"{counts.get(sp.BELOW, 0):,}", f"under {min_days} days of cover"),
        (sp.OK, f"{counts.get(sp.OK, 0):,}", f"{min_days}–{max_days} days"),
        (sp.ABOVE, f"{counts.get(sp.ABOVE, 0):,}", f"over {max_days} days"),
        ("To Restock", f"{scope['Restock Qty'].sum():,.0f}", "bags, up to the maximum"),
        ("Excess", f"{scope['Excess Qty'].sum():,.0f}", "bags above the maximum"),
    ])
    st.caption(
        f"Daily rate is the 90-day moving average (bags sold in 90 days ÷ 90); Rate 30d is the "
        f"last 30 days, and Trend % compares the two. Minimum = {min_days} days × daily rate, "
        f"maximum = {max_days} days × daily rate, checked against what the shop holds plus what "
        f"is on its way. A line needs {sp.ACTIVE_MIN_SOLD}+ sales in 90 days to be judged; fewer "
        "is a Slow Seller.")
    with st.container(border=True):
        theme.show(_status_by_shop(scope.assign(Bag=scope["SKU"]),
                                   f"Stock Levels by Shop — {'bags' if level == VIEW_BAG else 'SKUs'}"))
    with st.container(border=True):
        status = st.selectbox("Status", ["All"] + sp.STATUS_ORDER, key="minmax_status")
        t = scope if status == "All" else scope[scope["Status"] == status]
        name = "Bag" if level == VIEW_BAG else "SKU"
        t = t.assign(**{"Daily Rate": t["Daily Rate"].round(2), "Rate 30d": t["Rate 30d"].round(2)})
        grid.filterable_table(
            t[["Location", name, "Category", "Status", "Sold 90d", "Daily Rate", "Rate 30d",
               "Trend %", "Min Level", "Max Level", "In Shop", "In Transit", "On Hand",
               "Days of Cover", "Restock Qty", "Excess Qty"]]
            .sort_values(["Location", "Restock Qty"], ascending=[True, False]),
            pinned_columns=("Location", name), height=480)

    st.subheader("Moving Average for One Bag")
    bags = (base.groupby("Bag")["Sold 90d"].sum().sort_values(ascending=False))
    c1, c2 = st.columns(2)
    bag = c1.selectbox("Bag", bags.index.tolist(), key="ma_bag")
    where = c2.selectbox("Location", ["All locations"] + sorted(base["Location"].unique()),
                         key="ma_location")
    ids = base.loc[base["Bag"] == bag, "Product ID"].dropna().astype(int).unique().tolist()
    daily = db.run_query(queries.STOCK_DAILY_SALES,
                         {"product_ids": ids, "location": "" if where == "All locations" else where})
    if daily.empty:
        st.info("No sales of this bag in the last 180 days.")
        return
    days = pd.date_range(end=pd.Timestamp(cal.today), periods=180)
    series = (daily.assign(Date=pd.to_datetime(daily["Date"])).set_index("Date")["Sold"]
              .reindex(days, fill_value=0))
    ma90 = series.rolling(90, min_periods=30).mean()
    ma7 = series.rolling(7, min_periods=1).mean()
    rate = ma90.iloc[-1]
    with st.container(border=True):
        fig = go.Figure()
        fig.add_bar(x=series.index, y=series.values, name="Bags sold",
                    marker=dict(color=theme.GRIDLINE),
                    hovertemplate="%{x|%a %d %b}: %{y:,.0f}<extra></extra>")
        fig.add_scatter(x=ma7.index, y=ma7.values, name="7-day average",
                        line=dict(color=theme.CATEGORICAL[0], width=1.5),
                        hovertemplate="7-day: %{y:.1f}<extra></extra>")
        fig.add_scatter(x=ma90.index, y=ma90.values, name="90-day moving average",
                        line=dict(color=theme.CATEGORICAL[5], width=3),
                        hovertemplate="90-day: %{y:.2f} a day<extra></extra>")
        theme.apply_layout(fig, show_legend=True)
        fig.update_layout(title=f"{bag} — Bags Sold per Day · {where}", height=400,
                          hovermode="x unified")
        fig.update_xaxes(tickformat="%d %b")
        theme.show(fig)
        st.caption(f"At {rate:.2f} bags a day, {bag} needs a minimum of {rate * min_days:,.0f} "
                   f"and a maximum of {rate * max_days:,.0f} on hand ({where.lower()}).")


# ------------------------------------------------------- Warehouse/Store ---

EVENT_TYPES = ["Transfer", "Shoot List", "Complimentary", "Corporate Order", "Employee Order"]
EVENT_COLUMNS = ["Date", "Type", "Reference", "From", "To", "Detail", "Status", "Qty", "By"]
_EVENT_DATE = {"Date": st.column_config.DatetimeColumn(format="ddd D MMM, HH:mm")}


def render_warehouse() -> None:
    """The main events in Odoo's Warehouse/Store app (queries.WAREHOUSE_EVENTS)."""
    start, end = filters.date_range_control("warehouse", default="This Week")
    df = db.run_query(queries.WAREHOUSE_EVENTS, {"start_date": start, "end_date": end})
    waiting = df[df["Open"]]
    period = df[df["Date"].dt.date.between(start, end)]
    if df.empty:
        st.info("No warehouse activity for this period, and nothing waiting.")
        return

    by_type = period.groupby("Type")["Qty"].agg(["size", "sum"]).reindex(EVENT_TYPES, fill_value=0)
    _kpis([(t if t == "Complimentary" else f"{t}s", f"{by_type.loc[t, 'size']:,.0f}", f"{by_type.loc[t, 'sum']:,.0f} units")
           for t in EVENT_TYPES])

    st.subheader("Waiting on the store")
    if waiting.empty:
        st.success("Nothing is waiting.", icon="✅")
    else:
        st.caption("Submitted but not yet issued or delivered, and shoot lists with bags still out — "
                   "whatever the period above.")
        st.dataframe(waiting[[c for c in EVENT_COLUMNS if c not in ("From", "To")]],
                     hide_index=True, width="stretch", column_config=_EVENT_DATE)

    st.subheader(f"Events · {start:%d %b} to {end:%d %b %Y}")
    transfers = period[period["Type"] == "Transfer"]
    if not transfers.empty:
        with st.container(border=True):
            routes = (transfers.assign(Route=transfers["From"] + " → " + transfers["To"])
                      .groupby("Route")["Qty"].sum().nlargest(15).sort_values())
            fig = go.Figure()
            fig.add_bar(y=routes.index, x=routes.values, orientation="h",
                        marker=dict(color=theme.sequential_colors(len(routes)), cornerradius=4))
            theme.apply_layout(fig, show_legend=False)
            fig.update_layout(title="Units Transferred by Route", height=max(360, 28 * len(routes)))
            theme.show(fig, width="stretch")

    shown = st.pills("Show", EVENT_TYPES, selection_mode="multi", default=EVENT_TYPES,
                     key="warehouse_types", label_visibility="collapsed")
    with st.container(border=True):
        st.caption("Click a column header's filter icon to search or narrow that column.")
        grid.filterable_table(period.loc[period["Type"].isin(shown), EVENT_COLUMNS])


    _cbd_movement(start, end)


def _cbd_movement(start: date, end: date) -> None:
    """In, out and transferred out of CBD/Stock, and where to (queries.CBD_STOCK_MOVES)."""
    st.subheader(f"CBD/Stock movement · {start:%d %b} to {end:%d %b %Y}")
    mv = db.run_query(queries.CBD_STOCK_MOVES, {"start_date": start, "end_date": end})
    if mv.empty:
        st.info("Nothing moved in or out of CBD/Stock in this period.")
        return
    by_product = mv
    mv = mv.groupby(["Direction", "Kind", "Location"], as_index=False)[["Units", "Moves"]].sum()            .sort_values("Units", ascending=False)
    came_in, went_out = mv[mv["Direction"] == "In"], mv[mv["Direction"] == "Out"]
    out_kind = went_out.groupby("Kind")["Units"].sum()
    transferred = went_out[went_out["Kind"] == "Transferred Out"]
    _kpis([
        ("In", f"{came_in['Units'].sum():,.0f}", f"from {came_in['Location'].nunique():,} locations"),
        ("Out", f"{went_out['Units'].sum():,.0f}", "sold, transferred and adjusted"),
        ("Transferred Out", f"{out_kind.get('Transferred Out', 0):,.0f}",
         f"to {transferred['Location'].nunique():,} locations"),
        ("Sold", f"{out_kind.get('Sold', 0):,.0f}", "to customers"),
        ("Net Change", f"{came_in['Units'].sum() - went_out['Units'].sum():+,.0f}", "in minus out"),
    ])
    if not transferred.empty:
        with st.container(border=True):
            to = transferred.sort_values("Units")
            fig = go.Figure()
            fig.add_bar(y=to["Location"], x=to["Units"], orientation="h",
                        marker=dict(color=theme.sequential_colors(len(to)), cornerradius=4))
            theme.apply_layout(fig, show_legend=False)
            fig.update_layout(title="Transferred Out of CBD/Stock — by Destination",
                              height=max(360, 28 * len(to)))
            theme.show(fig, width="stretch")
    a, b = st.columns(2)
    for col, title, part in [(a, "Came in from", came_in), (b, "Went out to", went_out)]:
        with col:
            st.markdown(f"**{title}**")
            st.dataframe(part[["Location", "Kind", "Units", "Moves"]], hide_index=True, width="stretch",
                         column_config={"Units": st.column_config.NumberColumn(format="%d")})

    st.markdown("**Products moved — by colour**")
    with st.container(border=True):
        st.caption("Each colour of each bag, in and out of CBD/Stock over the period.")
        totals = by_product.pivot_table(index="Product", columns="Direction", values="Units",
                                        aggfunc="sum", fill_value=0).reindex(columns=["In", "Out"], fill_value=0)
        totals["Net"] = totals["In"] - totals["Out"]
        totals.insert(0, "Bag", totals.index.map(colors.strip_color))
        grid.filterable_table(totals.reset_index().sort_values(["Bag", "Product"])[["Bag", "Product", "In", "Out", "Net"]])
    with st.container(border=True):
        st.caption("The same, split by where it came from or went to. Filter the Location column to see one shop.")
        grid.filterable_table(by_product.assign(Bag=by_product["Product"].map(colors.strip_color))
                              [["Direction", "Kind", "Location", "Bag", "Product", "Units"]])


# --------------------------------------------------------------- Analysis ---

# shortcut: regions are hand-mapped from the shop names; add a new shop here when it opens.
REGIONS = {"Nairobi": ["Hazina", "Hilton", "Ktda", "Starmall", "Rongai", "Kitengela"],
           "Mt Kenya": ["Thika", "Nyeri", "Nanyuki", "Meru"], "Rift Valley": ["Nakuru", "Eldoret"],
           "Western & Nyanza": ["Kisumu", "Kisii", "Kakamega", "Busia"], "Coast": ["Mombasa"],
           "Online": ["Website"], "Uganda & Tanzania": ["Uganda", "Sinza"]}
URGENT, PLAN, OK_COVER = 14, 30, "Covered"  # days of cover that trigger a workplan line
# Heatmap bands: out, under a week, 1-4 weeks, over 4 weeks (bucket, colour, label)
# Heatmap bands, quiet tints so the red "out" cells are what the eye finds first.
BANDS = [("Out", "#e05252"), ("Under 7 days", "#f2a765"), ("7 to 30 days", "#8fd0a0"), ("Over 30 days", "#95bde6")]


def _hbar(fig: go.Figure, title: str, n: int, suffix: str = "", legend: bool = False) -> None:
    theme.apply_layout(fig, show_legend=legend)
    fig.update_layout(title=title, height=max(360, 30 * n + 110), xaxis=dict(ticksuffix=suffix))
    theme.show(fig, width="stretch")


def _colour(sku: str, bag: str) -> str:
    return sku[len(bag):].strip() or sku if str(sku).lower().startswith(str(bag).lower()) else sku


@st.cache_data(ttl=3600, show_spinner=False)
def _weekly_moves() -> pd.DataFrame:
    return db.run_query(queries.SHOP_STOCK_WEEKLY)


@st.fragment()
def render_analysis() -> None:
    position, demand, _, cal, shops = _load()
    f1, f2, _ = st.columns([1, 1, 2])
    mapped = {s for v in REGIONS.values() for s in v}
    regions = {**REGIONS, "Other": [s for s in shops if s not in mapped]}
    region = f1.selectbox("Region", ["All regions"] + [r for r, v in regions.items() if set(v) & set(shops)],
                          key="an_region")
    pool = shops if region == "All regions" else [s for s in shops if s in regions[region]]
    loc = f2.selectbox("Location", ["All locations"] + pool, key=f"an_loc_{region}")
    chosen = pool if loc == "All locations" else [loc]
    lv_all = sp.min_max(sp.shop_sku(position, demand, shops), 7, 30)
    lv = lv_all[lv_all["Location"].isin(chosen)].copy()
    # shop and transit stock follows the filter; the warehouses and cut bags serve every shop
    position = position[~position["Bucket"].isin(["Shop", "Transit"]) | position["Location"].isin(chosen)]
    sold = demand.groupby("Product ID")[["Revenue 90d", "Sold 90d"]].sum()
    lv["Price"] = lv["Product ID"].map(sold["Revenue 90d"] / sold["Sold 90d"]).fillna(
        sold["Revenue 90d"].sum() / sold["Sold 90d"].sum())
    selling = lv["Sold 90d"] >= sp.ACTIVE_MIN_SOLD
    headline = st.container()

    # ---- stock visibility per shop
    st.subheader("Stock visibility per shop")
    out = lv["Status"] == sp.OUT
    g = lv.assign(Selling=selling, Stocked=selling & (lv["On Hand"] > 0), Out=out, Below=lv["Status"] == sp.BELOW,
                  Dormant=lv["In Shop"].where(lv["Sold 90d"] == 0, 0),
                  Risk=(lv["Daily Rate"] * lv["Price"]).where(out, 0)).groupby("Location")
    shop = g[["In Shop", "In Transit", "Selling", "Stocked", "Out", "Below", "Dormant", "Daily Rate", "Risk"]].sum()
    shop.columns = ["In Shop", "In Transit", "Selling Lines", "In Stock", "Out of Stock", "Below Min",
                    "Dormant Units", "Daily Sales", "Sales at Risk / Day (KSh)"]
    shop["Availability %"] = (shop["In Stock"] / shop["Selling Lines"] * 100).round(0)
    shop["Days of Cover"] = (shop["In Shop"] / shop["Daily Sales"]).round(0)
    avail, risk = shop["In Stock"].sum() / shop["Selling Lines"].sum(), shop["Sales at Risk / Day (KSh)"].sum()
    _kpis([("Network Availability", f"{avail:.0%}", "selling lines in stock or on the way",
            f"Of every bag colour a shop sells regularly, {avail:.0%} are on its shelf or on their way. "
            "The rest are missed sales waiting to happen."),
           ("Lines Out of Stock", f"{shop['Out of Stock'].sum():,.0f}", "selling, none on hand or coming",
            "Bag colours that sell at a shop but have none there and none dispatched. Restock these first."),
           ("Sales at Risk", f"KSh {risk:,.0f}", f"a day · KSh {risk * 30:,.0f} a month",
            "What the out-of-stock lines would sell each day at their usual pace and price. "
            "This is the money lost while they stay empty."),
           ("Lines Below Min", f"{shop['Below Min'].sum():,.0f}", "under 7 days of cover",
            "Bag colours a shop still has, but not enough to last until the next dispatch reaches it."),
           ("Dormant Units", f"{shop['Dormant Units'].sum():,.0f}", "no sale in 90 days at that shop",
            "Bags sitting in a shop in a colour that has not sold there in 90 days. Move them where they sell.")])
    a, b = st.columns(2)
    ranked = shop.sort_values("Availability %")
    with a.container(border=True):
        fig = go.Figure(go.Bar(y=ranked.index, x=ranked["Availability %"], orientation="h",
                               marker=dict(color=[theme.status_color(v, 90, 75, higher_is_worse=False)
                                                  for v in ranked["Availability %"]], cornerradius=4),
                               text=ranked["Availability %"].map("{:.0f}%".format), textposition="outside"))
        _hbar(fig, "Availability: selling lines in stock", len(ranked), "%")
    with b.container(border=True):
        at_risk = shop.sort_values("Sales at Risk / Day (KSh)")
        fig = go.Figure(go.Bar(y=at_risk.index, x=at_risk["Sales at Risk / Day (KSh)"], orientation="h",
                               marker=dict(color=theme.STATUS["critical"], cornerradius=4)))
        _hbar(fig, "Sales at risk per day (KSh) from out-of-stock lines", len(at_risk))
    with st.container(border=True):
        grid.filterable_table(shop.round(0).reset_index().rename(columns={"Location": "Shop"}),
                              pinned_columns=("Shop",), height=420)
    trend = _availability_trend(lv, selling, chosen)

    # ---- best performers: sales against stock, and what the workshop should plan
    st.subheader("Best performers: sales against stock")
    c1, c2 = st.columns([1, 3])
    by = c1.segmented_control("By", ["Bag", "SKU"], default="Bag", key="an_by") or "Bag"
    top_n = c2.slider("Top products", 10, 50, 20, 5, key="an_top")
    lv["Bag"] = lv["SKU"].map(sp.family)
    pos = position.assign(Bag=position["SKU"].map(sp.family)).pivot_table(
        index=by, columns="Bucket", values="Qty", aggfunc="sum", fill_value=0).clip(lower=0).reindex(
        columns=["Shop", "Transit", "Warehouse", "Production"], fill_value=0)
    best = lv.groupby(by)[["Sold 30d", "Sold 90d"]].sum().nlargest(top_n, "Sold 30d").join(pos).fillna(0)
    best["Daily Rate"] = (best["Sold 30d"] / 30).round(1)
    best["Trend %"] = ((best["Sold 30d"] / 30) / (best["Sold 90d"] / 90) * 100 - 100).round(0)
    best["Shops Out"] = lv[selling & (lv["On Hand"] <= 0)].groupby(by).size().reindex(best.index, fill_value=0)
    ready = best[["Shop", "Transit", "Warehouse"]].sum(axis=1)
    best["Days of Cover"] = (ready / best["Daily Rate"]).round(0)
    best["Runs Out On"] = [cal.today + pd.Timedelta(days=d) if pd.notna(d) else pd.NaT for d in best["Days of Cover"]]
    best["Workplan"] = np.select([best["Days of Cover"] < URGENT, best["Days of Cover"] < PLAN],
                                 ["Urgent", "Add to workplan"], OK_COVER)
    best["Suggested Make"] = (best["Daily Rate"] * PLAN - ready - best["Production"]).clip(lower=0).round(0)
    queue = db.run_query(queries.WORKPLAN_DRAW_QUEUE)
    queue = queue[queue["Status"] != "Done"].assign(Bag=lambda q: q["Bag"].map(sp.family) if by == "Bag" else q["Bag"])
    best["Open in Workplan"] = queue.groupby("Bag")["Remaining"].sum().reindex(best.index, fill_value=0)
    best["Still to Plan"] = (best["Suggested Make"] - best["Open in Workplan"]).clip(lower=0)
    need = best["Workplan"] != OK_COVER
    unplanned = best[need & (best["Still to Plan"] > 0)]
    _kpis([("Urgent", f"{(best['Workplan'] == 'Urgent').sum()}", f"under {URGENT} days of cover",
            f"Top sellers whose stock runs out in under {URGENT} days at today's pace. "
            "Put them at the top of the workshop's workplan."),
           ("Add to Workplan", f"{(best['Workplan'] == 'Add to workplan').sum()}", f"{URGENT} to {PLAN} days",
            f"Top sellers with {URGENT} to {PLAN} days of stock left. Schedule them now so they do not become urgent."),
           ("Covered", f"{(~need).sum()}", f"{PLAN}+ days",
            f"Top sellers with more than {PLAN} days of stock across shops and warehouses. No production needed yet."),
           ("Suggested to Make", f"{best['Suggested Make'].sum():,.0f}", f"for {PLAN} days of cover",
            f"Bags the workshop should make so every top seller has {PLAN} days of stock, after counting bags already cut."),
           ("Not Yet in Workplan", f"{best['Still to Plan'].sum():,.0f}", f"{len(unplanned)} products",
            "What is left of Suggested to Make after the draw requests already open on the Workplan page. "
            "Only this part needs a new plan.")])
    a, b = st.columns(2)
    order = best.sort_values("Sold 30d")
    with a.container(border=True):
        fig = go.Figure()
        fig.add_bar(y=order.index, x=order["Sold 30d"], name="Sold, last 30 days", orientation="h",
                    marker=dict(color=theme.CATEGORICAL[0]))
        fig.add_bar(y=order.index, x=ready.reindex(order.index), name="Stock ready (shops + warehouse)",
                    orientation="h", marker=dict(color=theme.OTHER))
        fig.update_layout(barmode="group")
        _hbar(fig, "Sold in 30 days against stock ready", len(order) * 1.3, legend=True)
    with b.container(border=True):
        fig = go.Figure(go.Bar(y=order.index, x=order["Days of Cover"].clip(upper=120), orientation="h",
                               marker=dict(color=order["Workplan"].map({"Urgent": theme.STATUS["critical"],
                                           "Add to workplan": theme.STATUS["warning"], OK_COVER: theme.STATUS["good"]}),
                                           cornerradius=4),
                               customdata=order["Runs Out On"].map(lambda d: f"{d:%a %d %b}" if pd.notna(d) else "—"),
                               hovertemplate="%{y}: %{x:.0f} days, runs out %{customdata}<extra></extra>"))
        for x in (URGENT, PLAN):
            fig.add_vline(x=x, line_dash="dot", line_color=theme.OTHER)
        _hbar(fig, f"Days of cover, with lines at {URGENT} and {PLAN} days", len(order) * 1.3)
    st.caption("Days of cover is stock in shops, in transit and in the warehouses divided by the last 30 days' "
               f"daily sales; Runs Out On is today plus that. Suggested Make tops each product up to {PLAN} days "
               "after counting bags already cut. Open in Workplan is what open draw requests still have to draw.")
    table = best.rename(columns={"Shop": "In Shops", "Transit": "In Transit", "Warehouse": "In Warehouse",
                                 "Production": "Cut, in Production"}).reset_index()
    cols = [by, "Sold 30d", "Daily Rate", "Trend %", "In Shops", "In Transit", "In Warehouse", "Cut, in Production",
            "Shops Out", "Days of Cover", "Runs Out On", "Workplan", "Suggested Make", "Open in Workplan",
            "Still to Plan"]
    with st.container(border=True):
        grid.filterable_table(table[cols], pinned_columns=(by,), height=480)
    st.download_button("Download workplan list (CSV)",
                       table.loc[table["Workplan"] != OK_COVER, cols].to_csv(index=False).encode("utf-8"),
                       file_name="best_sellers_workplan.csv", mime="text/csv", key="an_dl")

    _heatmap(lv, best.index, by)
    _colour_balance(lv, position, best.index if by == "Bag" else best.index.map(sp.family).unique())
    moves = _transfers(lv_all, chosen)

    # ---- the headline, written last from the numbers above
    weak = shop[shop["Availability %"] < 60].sort_values("Availability %").index.tolist()
    urgent = best[best["Workplan"] == "Urgent"]
    lines = [f"Availability is **{avail:.0%}**"
             + (f"; {', '.join(weak[:4])}{' and others' if len(weak) > 4 else ''} {'is' if len(weak) == 1 else 'are'} below 60%." if weak else "."),
             f"**{shop['Out of Stock'].sum():,.0f}** selling lines are out of stock, about "
             f"**KSh {risk:,.0f} a day** in missed sales."]
    if len(urgent):
        lines.append(f"**{len(urgent)}** top sellers run out within {URGENT} days: " + ", ".join(
            f"{i} ({d:%d %b})" for i, d in urgent["Runs Out On"].items())
            + f". {(urgent['Still to Plan'] > 0).sum()} of them still need production planned.")
    if len(moves):
        lines.append(f"**{moves['Qty'].sum():,.0f}** bags could move between shops to fill gaps instead of being made.")
    if trend is not None:
        lines.append(trend)
    with headline:
        st.info("  \n".join(lines), icon="📌")


def _availability_trend(lv: pd.DataFrame, selling: pd.Series, shops: list[str]) -> str | None:
    """Availability at each of the last 12 week-ends: today's shelf stock less the moves since."""
    st.markdown("**Availability over the last 12 weeks**")
    net = _weekly_moves()
    if net.empty:
        st.caption("No stock movement to rebuild the trend from.")
        return None
    lines = lv.loc[selling, ["Location", "Product ID", "In Shop"]]
    net = net.merge(lines[["Location", "Product ID"]], on=["Location", "Product ID"])
    weeks = sorted(pd.to_datetime(net["Week"]).dt.date.unique())
    net["Week"] = pd.to_datetime(net["Week"]).dt.date
    pick = shops[0] if len(shops) == 1 else st.selectbox(
        "Shop", ["All shops"] + shops, key=f"an_trend_{hash(tuple(shops))}", label_visibility="collapsed")
    rows = []
    for w in weeks:
        after = net[net["Week"] > w].groupby(["Location", "Product ID"])["Net"].sum()
        held = lines.set_index(["Location", "Product ID"])["In Shop"].sub(after, fill_value=0).reindex(
            lines.set_index(["Location", "Product ID"]).index)
        stocked = (held > 0).groupby(level="Location").mean()
        rows.append({"Week ending": w + pd.Timedelta(days=6), "All shops": (held > 0).mean(), **stocked.to_dict()})
    t = pd.DataFrame(rows).set_index("Week ending") * 100
    with st.container(border=True):
        fig = go.Figure(go.Scatter(x=t.index, y=t[pick], mode="lines+markers",
                                   line=dict(color=theme.CATEGORICAL[0], width=2.5)))
        theme.apply_layout(fig, show_legend=False)
        fig.update_layout(title=f"Selling lines on the shelf at week end · {pick}", height=320,
                          yaxis=dict(ticksuffix="%", rangemode="tozero"))
        theme.show(fig, width="stretch")
    st.caption("Rebuilt from stock moves: each week-end's shelf stock is today's less everything that moved since. "
               "It uses today's list of selling lines and counts stock on the shelf only, not in transit.")
    first, last = t["All shops"].iloc[0], t["All shops"].iloc[-1]
    return f"Shelf availability has gone from {first:.0f}% to {last:.0f}% over 12 weeks."


def _heatmap(lv: pd.DataFrame, items: pd.Index, by: str) -> None:
    st.subheader("Where the top sellers are missing")
    cell = lv[lv[by].isin(items)].groupby(["Location", by]).agg(Stock=("On Hand", "sum"), Sold=("Sold 30d", "sum"))
    cell["Cover"] = (cell["Stock"] / (cell["Sold"] / 30)).replace(np.inf, 999)  # stocked, no sales: plenty
    days = cell["Cover"].unstack(by).reindex(columns=items)
    band = days.apply(lambda c: pd.cut(c, [-np.inf, 0.5, 7, 30, np.inf], labels=False)).where(days.notna())
    worst_first = (band == 0).sum(axis=1).sort_values(ascending=False).index
    days, band = days.loc[worst_first], band.loc[worst_first]
    grid = lambda col: cell[col].unstack(by).reindex(index=worst_first, columns=items).fillna(0).values
    stock_sold = np.dstack([grid("Stock"), grid("Sold")])
    # stepped colour scale: each band one flat colour, labelled in the colour bar
    steps = [[edge, colour] for i, (_, colour) in enumerate(BANDS) for edge in (i / 4, (i + 1) / 4)]
    fig = go.Figure(go.Heatmap(
        z=band.values, x=band.columns, y=band.index, zmin=-0.5, zmax=3.5, colorscale=steps, xgap=3, ygap=3,
        text=days.map(lambda d: "" if pd.isna(d) else "99+" if d > 99 else f"{d:.0f}").values,
        texttemplate="%{text}", textfont=dict(size=11, color="#1f2328"),
        customdata=stock_sold,
        hovertemplate="<b>%{y}</b> · %{x}<br>Stock: %{customdata[0]:,.0f}<br>Sold last 30 days: %{customdata[1]:,.0f}"
                      "<br>%{text} days of cover<extra></extra>",
        colorbar=dict(tickvals=[0, 1, 2, 3], ticktext=[label for label, _ in BANDS], thickness=14, len=0.6,
                      outlinewidth=0, title=dict(text="Days of cover", side="top"))))
    theme.apply_layout(fig, show_legend=False)
    # a real title: with none set, Plotly printed "undefined" in the corner
    fig.update_layout(title="Days of cover by shop and product · shops with the most gaps at the top",
                      height=max(460, 28 * len(band) + 150), margin=dict(l=8, r=8, b=8), hovermode="closest",
                      xaxis=dict(side="bottom", tickangle=-35, showgrid=False),
                      yaxis=dict(showgrid=False, autorange="reversed"))
    with st.container(border=True):
        theme.show(fig, width="stretch")
    st.caption("Each cell is that shop's stock of the product (shelf and on the way) divided by its last 30 days' "
               "daily sales. A blank cell means the shop neither stocks nor sold it.")


def _colour_balance(lv: pd.DataFrame, position: pd.DataFrame, bags) -> None:
    st.subheader("Colour balance of the top sellers")
    stock = position[position["Bucket"].isin(["Shop", "Transit", "Warehouse"])].groupby("SKU")["Qty"].sum().clip(lower=0)
    c = lv[lv["Bag"].isin(bags)].groupby(["Bag", "SKU"], as_index=False)["Sold 30d"].sum()
    c["Stock"] = c["SKU"].map(stock).fillna(0)
    c["Colour"] = [_colour(s, b) for s, b in zip(c["SKU"], c["Bag"])]
    for col in ("Sold 30d", "Stock"):
        c[f"{col} Share %"] = (c[col] / c.groupby("Bag")[col].transform("sum") * 100).round(0)
    c["Gap (pts)"] = c["Stock Share %"] - c["Sold 30d Share %"]
    c["Balance"] = np.select([c["Gap (pts)"] <= -10, c["Gap (pts)"] >= 10], ["Starved", "Overstocked"], "Balanced")
    bag = st.selectbox("Bag", list(bags), key="an_colour_bag")
    one = c[c["Bag"] == bag].sort_values("Sold 30d Share %")
    a, b = st.columns([3, 2])
    with a.container(border=True):
        fig = go.Figure()
        fig.add_bar(y=one["Colour"], x=one["Sold 30d Share %"], name="Share of sales", orientation="h",
                    marker=dict(color=theme.CATEGORICAL[0]))
        fig.add_bar(y=one["Colour"], x=one["Stock Share %"], name="Share of stock", orientation="h",
                    marker=dict(color=theme.OTHER))
        fig.update_layout(barmode="group")
        _hbar(fig, f"{bag}: each colour's share of sales and of stock", len(one) * 1.6, "%", legend=True)
    with b:
        flagged = c[c["Balance"] != "Balanced"].sort_values("Gap (pts)")
        st.markdown(f"**{(c['Balance'] == 'Starved').sum()} starved, {(c['Balance'] == 'Overstocked').sum()} "
                    "overstocked colours across the top sellers**")
        st.dataframe(flagged[["Bag", "Colour", "Sold 30d Share %", "Stock Share %", "Gap (pts)", "Balance"]],
                     hide_index=True, width="stretch", height=360)
    st.caption("A colour is starved when its share of the bag's stock is 10 points or more below its share of the "
               "bag's sales, and overstocked when it is 10 points or more above. Stock counts shops, transit and "
               "the warehouses.")


def _transfers(lv: pd.DataFrame, chosen: list[str]) -> pd.DataFrame:
    """Matched across every shop, then kept where the filtered shops send or receive."""
    st.subheader("Move before you make: shop-to-shop transfers")
    moves = sp.transfers(lv)
    moves = moves[moves["From"].isin(chosen) | moves["To"].isin(chosen)]
    if moves.empty:
        st.success("No shop has spare stock of a colour another shop is short of.", icon="✅")
        return moves
    _kpis([("Bags to Move", f"{moves['Qty'].sum():,.0f}", f"{len(moves):,} transfers",
            "Bags sitting idle or above max at one shop that another shop is out of or short of, same bag and colour."),
           ("From Dormant Stock", f"{moves.loc[moves['Why'] == 'Dormant at source', 'Qty'].sum():,.0f}",
            "no sale at the source in 90 days", "These bags are not selling where they are. Moving them turns "
            "dead stock into sales."),
           ("Shops Receiving", f"{moves['To'].nunique()}", f"from {moves['From'].nunique()} shops",
            "Shops whose gaps can be filled now, without waiting for production.")])
    routes = moves.groupby(["From", "To"], as_index=False)["Qty"].sum().nlargest(15, "Qty").iloc[::-1]
    a, b = st.columns([2, 3])
    with a.container(border=True):
        fig = go.Figure(go.Bar(y=routes["From"] + " → " + routes["To"], x=routes["Qty"], orientation="h",
                               marker=dict(color=theme.CATEGORICAL[4], cornerradius=4)))
        _hbar(fig, "Biggest routes", len(routes))
    with b.container(border=True):
        grid.filterable_table(moves.drop(columns="Product ID").sort_values(["From", "Qty"], ascending=[True, False]),
                              pinned_columns=("SKU",), height=420)
    st.download_button("Download transfer list (CSV)", moves.drop(columns="Product ID").to_csv(index=False).encode(),
                       file_name="shop_transfers.csv", mime="text/csv", key="an_dl_moves")
    return moves


SECTIONS = {"🏪 Shop Stocks": render_shop_stock, "🔮 Stock Prediction & Movement": render_prediction,
            "🏬 Warehouse/Store": render_warehouse, "📊 Analysis": render_analysis}
SECTIONS[_section(list(SECTIONS), "stock_page_section")]()

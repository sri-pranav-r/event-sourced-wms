import copy
import hashlib
from types import SimpleNamespace

import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from simulation import (
    init_state,
    reset_state,
    run_simulation_step,
    simulate_inbound_surge,
    simulate_outbound_surge,
    simulate_stabilized_flow,
)
from analytics import (
    compute_abc_classification,
    validate_ledger,
    validate_ledger_detailed,
    reconstruct_inventory_from_events,
    benchmark_replay,
)


st.set_page_config(layout="wide", page_title="Event-Sourced Warehouse Simulator")
st.markdown("## Event-Sourced Warehouse Simulator")
st.caption("Append-only ledger · FIFO batch aging · SHA-256 hash chain")

# ── Global CSS tweaks ──────────────────────────────────────────────────────────
st.markdown(
    """
    <style>
    /* Tab labels — larger and bolder */
    button[data-baseweb="tab"] {
        font-size: 0.95rem !important;
        font-weight: 600 !important;
        letter-spacing: 0.01em;
    }
    /* Company-view radio label ("Viewing") */
    div[data-testid="stRadio"] label:first-child {
        font-size: 0.8rem !important;
        font-weight: 600 !important;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        color: #666;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

init_state(st.session_state)
wh = st.session_state.warehouse

# Derive inventory state by replaying the full event ledger —
# no mutable snapshot is read directly for display purposes.
replayed_stock = reconstruct_inventory_from_events(wh)

# Session state for fault injection demos
if "injected_fault" not in st.session_state:
    st.session_state.injected_fault = None
if "ledger_fault" not in st.session_state:
    st.session_state.ledger_fault = None

# Compute tamper-aware event list ONCE at the top — both Ledger and Dispute tabs
# read from this so they always show the same state.
_active_fault = st.session_state.ledger_fault

# Safety guard: if a stale fault index points beyond the current event list
# (e.g. after a reset), clear it so the page doesn't crash.
if _active_fault and _active_fault["index"] >= len(wh.events):
    st.session_state.ledger_fault = None
    _active_fault = None

display_events = copy.deepcopy(wh.events) if _active_fault else wh.events
if _active_fault:
    display_events[_active_fault["index"]].quantity = _active_fault["modified_qty"]

# Reconstruct stock from tampered events — used in Dispute tab so metrics
# reflect the tampered state rather than the real ledger.
_disp_wh = SimpleNamespace(skus=wh.skus, events=display_events)
display_replayed_stock = reconstruct_inventory_from_events(_disp_wh)


# ------------------------------------------------------
# Sidebar
# ------------------------------------------------------
st.sidebar.markdown("## Simulation Controls")
st.sidebar.markdown("### Quick Scenarios")

st.sidebar.button(
    "Inbound Surge",
    on_click=simulate_inbound_surge,
    args=(st.session_state,),
    use_container_width=True,
)

all_zero = all(s.stock == 0 for s in wh.skus.values())

st.sidebar.button(
    "Outbound Surge",
    on_click=simulate_outbound_surge,
    args=(st.session_state,),
    use_container_width=True,
    disabled=all_zero,
)

st.sidebar.button(
    "Stabilized Flow",
    on_click=simulate_stabilized_flow,
    args=(st.session_state,),
    use_container_width=True,
)

st.sidebar.markdown("---")
st.sidebar.markdown("### Manual Controls")

with st.sidebar.expander("Time & Event Dynamics"):
    steps = st.slider("Simulation steps", 1, 10, 1)
    events_per_step = st.slider("Events per step", 1, 10, 5)
    days_per_step = st.slider("Days per step", 0.25, 5.0, 1.0, 0.25)

with st.sidebar.expander("Flow Composition"):
    inbound_fraction = st.slider("Inbound vs outbound mix", 0.0, 1.0, 0.6)

with st.sidebar.expander("Demand & Volatility"):
    demand_volatility = st.slider("Demand volatility", 0.0, 1.0, 0.2)

if st.sidebar.button("Run Manual Simulation Step", use_container_width=True):
    run_simulation_step(
        st.session_state,
        steps,
        events_per_step,
        inbound_fraction,
        demand_volatility,
    )

st.sidebar.markdown("---")


def _reset_all(session_state):
    """Reset warehouse AND clear any active tamper/fault state."""
    reset_state(session_state)
    session_state.ledger_fault = None
    session_state.injected_fault = None


st.sidebar.button(
    "Reset Simulation",
    on_click=_reset_all,
    args=(st.session_state,),
    use_container_width=True,
)


# ------------------------------------------------------
# Company Selector — main area, above KPIs
# Horizontal radio renders as a segmented filter control.
# ------------------------------------------------------
company_view = st.radio(
    "Viewing",
    ["All Companies", "Company_A", "Company_B"],
    horizontal=True,
    label_visibility="visible",
)


def company_filter(sku):
    return company_view == "All Companies" or sku.owner_id == company_view


filtered_skus = [s for s in wh.skus.values() if company_filter(s)]


# ------------------------------------------------------
# KPIs
# ------------------------------------------------------
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Total SKUs", len(filtered_skus))
k2.metric("Total Stock Units", sum(replayed_stock.get(s.sku, 0) for s in filtered_skus))
k3.metric("Stockouts", sum(1 for s in filtered_skus if replayed_stock.get(s.sku, 0) == 0))
k4.metric("Active Batches", sum(len(s.batches) for s in filtered_skus))

chain_ok = validate_ledger(wh.events) if wh.events else True
k5.metric("Chain Status", "Valid" if chain_ok else "Tampered")

# Capacity warning
MAX_CAPACITY = 2000
current_total = sum(replayed_stock.get(s.sku, 0) for s in filtered_skus)
if current_total > 0.85 * MAX_CAPACITY:
    st.warning(f"⚠️ Warehouse nearing capacity: {current_total}/{MAX_CAPACITY} units")

st.markdown("---")


tab_inventory, tab_forecasts, tab_ledger, tab_iot, tab_performance, tab_dispute = st.tabs(
    ["Inventory", "Forecasts", "Ledger", "IoT & Alerts", "Performance", "Dispute Simulation"]
)


# ------------------------------------------------------
# Aging heat helper
# ------------------------------------------------------
def aging_color(val):
    if val <= 7:
        return "background-color: #e8f5e9"
    elif val <= 30:
        return "background-color: #fff8e1"
    else:
        return "background-color: #fdecea"


# ======================================================
# INVENTORY TAB
# ======================================================
with tab_inventory:
    abc_map = compute_abc_classification(wh)

    rows = []
    for s in filtered_skus:
        # Batch-level FIFO aging: age is measured from the oldest batch
        # still on the shelf, not from the last inbound movement.
        if s.batches:
            oldest_step = s.batches[0]["step"]
            age_days = int((wh.total_steps - oldest_step) * days_per_step)
        else:
            age_days = 0

        if age_days <= 7:
            bucket = "0–7 days"
        elif age_days <= 30:
            bucket = "8–30 days"
        else:
            bucket = "30+ days"

        rows.append({
            "SKU": s.sku,
            "Name": s.name,
            "Company": s.owner_id,
            "Location": s.location,
            "Current Stock": replayed_stock.get(s.sku, 0),
            "Reorder Point": s.reorder_point,
            "ABC": abc_map.get(s.sku, "–"),
            "Batch Age (d)": age_days,
            "Status": "OK" if replayed_stock.get(s.sku, 0) > s.reorder_point else "Reorder",
        })

    df = pd.DataFrame(rows)

    # Full-width SKU summary table
    def _status_color(val):
        if val == "Reorder":
            return "background-color: #fdecea; color: #b71c1c; font-weight: 600"
        elif val == "OK":
            return "background-color: #e8f5e9; color: #1b5e20"
        return ""

    styled_df = (
        df.style
        .applymap(aging_color, subset=["Batch Age (d)"])
        .applymap(_status_color, subset=["Status"])
    )
    st.dataframe(
        styled_df,
        use_container_width=True,
        height=220,
    )

    st.markdown("---")

    # --------------------------------------------------
    # Build batch-level data (shared by chart + table)
    # --------------------------------------------------
    batch_chart_rows = []
    batch_rows = []
    for s in filtered_skus:
        for batch_num, b in enumerate(s.batches, start=1):
            b_age = int((wh.total_steps - b["step"]) * days_per_step)
            if b_age <= 7:
                b_bucket = "0–7 days (fresh)"
            elif b_age <= 30:
                b_bucket = "8–30 days"
            else:
                b_bucket = "30+ days (stale)"

            batch_chart_rows.append({
                "SKU": s.sku,
                "Units": b["qty"],
                "Age Bucket": b_bucket,
            })
            batch_rows.append({
                "FIFO": "← next out" if batch_num == 1 else "",
                "SKU": s.sku,
                "Batch #": batch_num,
                "Units": b["qty"],
                "Arrived (step)": b["step"],
                "Age (days)": b_age,
                "Status": "🟢 Fresh" if b_age <= 7 else ("🟡 Aging" if b_age <= 30 else "🔴 Stale"),
            })

    col_chart, col_detail = st.columns([1, 1], gap="large")

    with col_chart:
        if batch_chart_rows:
            bcd = (
                pd.DataFrame(batch_chart_rows)
                  .groupby(["SKU", "Age Bucket"], as_index=False)["Units"]
                  .sum()
            )
            bucket_order = ["0–7 days (fresh)", "8–30 days", "30+ days (stale)"]
            bcd["Age Bucket"] = pd.Categorical(
                bcd["Age Bucket"], categories=bucket_order, ordered=True
            )
            bcd = bcd.sort_values(["SKU", "Age Bucket"])

            fig_aging = px.bar(
                bcd,
                x="SKU",
                y="Units",
                color="Age Bucket",
                color_discrete_map={
                    "0–7 days (fresh)": "#66bb6a",
                    "8–30 days": "#ffa726",
                    "30+ days (stale)": "#ef5350",
                },
                barmode="stack",
                title="Stock units on shelf by batch age",
                height=380,
            )
            fig_aging.update_layout(
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                margin=dict(t=60, b=0),
            )
            st.plotly_chart(fig_aging, use_container_width=True)
        else:
            st.info("No batch data yet.")

    with col_detail:
        st.markdown("##### FIFO Batch Detail")
        st.caption(
            "Each row is one inbound shipment still on the shelf. "
            "Outbound events consume oldest batches first. "
            "🟢 ≤7 d · 🟡 8–30 d · 🔴 30+ d"
        )
        if batch_rows:
            batch_df = pd.DataFrame(batch_rows)

            def _batch_age_color(val):
                if val <= 7:
                    return "background-color: #e8f5e9"
                elif val <= 30:
                    return "background-color: #fff8e1"
                else:
                    return "background-color: #fdecea"

            st.dataframe(
                batch_df.style.applymap(_batch_age_color, subset=["Age (days)"]).hide(axis="index"),
                use_container_width=True,
                height=380,
            )
        else:
            st.info("No batches currently on shelf.")

    # --------------------------------------------------
    # ROW 2 — Flow & Trend
    # Left: Inbound vs Outbound (what moved) | Right: Inventory Timeline (how stock trended)
    # Both derived purely from the event ledger.
    # --------------------------------------------------
    st.markdown("---")
    st.subheader("Flow & Trend")
    st.caption("Both panels are computed directly from the event ledger — no stored totals used.")

    col_flow, col_timeline = st.columns([1, 1], gap="large")

    with col_flow:
        # Inbound vs Outbound balance per SKU — totals derived purely from wh.events
        flow_data = {s.sku: {"Inbound": 0, "Outbound": 0} for s in filtered_skus}
        for e in wh.events:
            if e.sku in flow_data:
                if e.event_type in ("ITEM_IN", "inbound"):
                    flow_data[e.sku]["Inbound"] += e.quantity
                elif e.event_type in ("ITEM_OUT", "outbound"):
                    flow_data[e.sku]["Outbound"] += e.quantity

        flow_rows = [
            {"SKU": sku, "Direction": direction, "Units": units}
            for sku, d in flow_data.items()
            for direction, units in d.items()
        ]

        if any(r["Units"] > 0 for r in flow_rows):
            fig_flow = px.bar(
                pd.DataFrame(flow_rows),
                x="SKU",
                y="Units",
                color="Direction",
                barmode="group",
                color_discrete_map={"Inbound": "#42a5f5", "Outbound": "#ef5350"},
                title="Inbound vs Outbound units per SKU",
                height=340,
            )
            fig_flow.update_layout(
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                margin=dict(t=60, b=0),
            )
            st.plotly_chart(fig_flow, use_container_width=True)
        else:
            st.info("Run a simulation to see flow data.")

    with col_timeline:
        if wh.fg_history:
            fig_tl = px.line(
                pd.DataFrame({"Step": range(len(wh.fg_history)), "Units on Hand": wh.fg_history}),
                x="Step",
                y="Units on Hand",
                markers=True,
                title="Total stock on hand over time",
                height=340,
            )
            reorder_threshold = sum(s.reorder_point for s in filtered_skus)
            fig_tl.add_hrect(
                y0=0, y1=reorder_threshold, fillcolor="red", opacity=0.08,
                annotation_text="reorder zone", annotation_position="top left",
            )
            fig_tl.update_yaxes(rangemode="nonnegative")
            fig_tl.update_layout(margin=dict(t=60, b=0))
            st.plotly_chart(fig_tl, use_container_width=True)
        else:
            st.info("Run a simulation to see the stock timeline.")

    # --------------------------------------------------
    # ROW 3 — Risk & Action
    # Left: ABC × Aging Risk matrix (classification risk) | Right: Inventory Alerts (what to act on)
    # --------------------------------------------------
    st.markdown("---")

    col_risk, col_alerts = st.columns([4, 6], gap="large")

    with col_risk:
        st.markdown("**ABC × Aging Risk**")
        st.caption(
            "How many SKUs of each ABC class fall into each aging bucket. "
            "A-class items in the stale column are the highest-priority risk."
        )

        age_buckets = {"🟢 Fresh (≤7d)": [], "🟡 Aging (8–30d)": [], "🔴 Stale (30+d)": []}
        abc_classes = ["A", "B", "C", "–"]

        matrix = {abc: {bucket: 0 for bucket in age_buckets} for abc in abc_classes}

        for s in filtered_skus:
            abc = abc_map.get(s.sku, "–")
            if s.batches:
                age = int((wh.total_steps - s.batches[0]["step"]) * days_per_step)
            else:
                age = 0
            if age <= 7:
                b = "🟢 Fresh (≤7d)"
            elif age <= 30:
                b = "🟡 Aging (8–30d)"
            else:
                b = "🔴 Stale (30+d)"
            matrix[abc][b] += 1

        matrix_df = pd.DataFrame(matrix).T.loc[abc_classes]
        matrix_df.index.name = "ABC"
        # Hide the "–" (unclassified) row when no SKUs have been classified yet
        matrix_df = matrix_df.loc[~((matrix_df.index == "–") & (matrix_df.sum(axis=1) == 0))]

        def _cell_bg(row):
            colors = []
            for col in row.index:
                v = row[col]
                if v == 0:
                    colors.append("background-color: #f9f9f9")
                elif col == "🔴 Stale (30+d)" and row.name == "A":
                    colors.append("background-color: #fdecea; font-weight:600")
                elif col == "🟡 Aging (8–30d)" and row.name == "A":
                    colors.append("background-color: #fff8e1")
                elif col == "🔴 Stale (30+d)":
                    colors.append("background-color: #fdecea")
                else:
                    colors.append("")
            return colors

        st.dataframe(
            matrix_df.style.apply(_cell_bg, axis=1).format("{:.0f}"),
            use_container_width=True,
            height=210,
        )

    with col_alerts:
        st.markdown("**Inventory Alerts**")
        st.caption("Actionable flags derived from the current ledger state.")

        risk_a = df[(df["ABC"] == "A") & (df["Status"] == "Reorder")]
        if not risk_a.empty:
            st.error("A-class SKUs at reorder risk")
            st.dataframe(risk_a[["SKU", "Current Stock", "Reorder Point"]], use_container_width=True)

        stockouts = df[df["Current Stock"] == 0]
        if not stockouts.empty:
            st.warning("Stockouts detected")
            st.dataframe(stockouts[["SKU", "Company"]], use_container_width=True)

        slow = df[df["Batch Age (d)"] > 30]
        if not slow.empty:
            st.warning("Slow-moving inventory detected")
            st.dataframe(slow[["SKU", "Current Stock", "Batch Age (d)"]], use_container_width=True)

        if risk_a.empty and stockouts.empty and slow.empty:
            st.success("No critical inventory risks detected.")


# ======================================================
# FORECASTS TAB
# ======================================================
with tab_forecasts:
    st.markdown("### Demand Forecast & Reorder Outlook")
    st.caption(
        "Projected from the average outbound rate observed in the event ledger. "
        "Assumes no new inbound — shows how long current stock will last."
    )

    if not wh.events or wh.total_steps == 0:
        st.info("Run a simulation to generate forecast data.")
    else:
        abc_map_f = compute_abc_classification(wh)

        # Compute per-SKU outbound totals from the ledger
        outbound_totals = {s.sku: 0 for s in filtered_skus}
        for e in wh.events:
            if e.sku in outbound_totals and e.event_type in ("ITEM_OUT", "outbound"):
                outbound_totals[e.sku] += e.quantity

        rate_per_step = {
            sku: qty / wh.total_steps
            for sku, qty in outbound_totals.items()
        }

        # Build runway table
        forecast_data = []
        for s in filtered_skus:
            current = replayed_stock.get(s.sku, 0)
            rate = rate_per_step.get(s.sku, 0)
            rp = s.reorder_point

            if rate > 0 and current > rp:
                runway = (current - rp) / rate
            elif current <= rp:
                runway = 0.0
            else:
                runway = 999.0  # no outbound demand yet

            forecast_data.append({
                "SKU": s.sku,
                "ABC": abc_map_f.get(s.sku, "–"),
                "Stock": current,
                "Reorder At": rp,
                "Avg Demand / Step": round(rate, 2),
                "Runway (steps)": round(runway, 1) if runway < 999 else "∞",
                "Risk": (
                    "🔴 Reorder Now" if runway <= 0
                    else "🟠 Urgent" if runway <= 3
                    else "🟡 Watch" if runway <= 7
                    else "🟢 OK"
                ),
            })

        forecast_df = pd.DataFrame(forecast_data)

        col_tbl, col_chart = st.columns([1, 1], gap="large")

        with col_tbl:
            st.markdown("**Reorder Runway per SKU**")

            def _risk_bg(val):
                if "Reorder Now" in str(val):
                    return "background-color: #fdecea; font-weight: 600"
                elif "Urgent" in str(val):
                    return "background-color: #ffe0b2"
                elif "Watch" in str(val):
                    return "background-color: #fff8e1"
                elif "OK" in str(val):
                    return "background-color: #e8f5e9"
                return ""

            st.dataframe(
                forecast_df.style
                    .applymap(_risk_bg, subset=["Risk"])
                    .format({"Avg Demand / Step": "{:.2f}"})
                    .hide(axis="index"),
                use_container_width=True,
                height=260,
            )

        with col_chart:
            # Runway bar chart — shorter bar = more urgent
            numeric_runway = forecast_df["Runway (steps)"].apply(
                lambda x: 20.0 if x == "∞" else float(x)
            )

            def _bar_color(r):
                if r <= 0:
                    return "#ef5350"
                elif r <= 3:
                    return "#ffa726"
                elif r <= 7:
                    return "#ffee58"
                return "#66bb6a"

            bar_colors = [_bar_color(r) for r in numeric_runway]
            bar_labels = [str(r) for r in forecast_df["Runway (steps)"]]

            fig_runway = go.Figure(go.Bar(
                x=forecast_df["SKU"],
                y=numeric_runway,
                marker_color=bar_colors,
                text=bar_labels,
                textposition="outside",
            ))
            fig_runway.add_hline(
                y=3, line_dash="dash", line_color="#ef5350",
                annotation_text="urgent (3 steps)", annotation_position="top right",
            )
            fig_runway.add_hline(
                y=7, line_dash="dot", line_color="#ffa726",
                annotation_text="watch (7 steps)", annotation_position="top right",
            )
            fig_runway.update_layout(
                title="Steps of stock runway before hitting reorder point",
                yaxis_title="Steps remaining",
                showlegend=False,
                height=320,
                margin=dict(t=60, b=0),
            )
            st.plotly_chart(fig_runway, use_container_width=True)

        st.markdown("---")

        # Projected stock trajectories for next 10 steps
        st.markdown("**Projected Stock Trajectories (next 10 steps)**")
        st.caption("Assumes no new inbound events — pure demand-rate extrapolation.")

        FORECAST_STEPS = 10
        proj_rows = []
        for s in filtered_skus:
            current = replayed_stock.get(s.sku, 0)
            rate = rate_per_step.get(s.sku, 0)
            rp = s.reorder_point
            for fstep in range(FORECAST_STEPS + 1):
                proj_rows.append({
                    "SKU": s.sku,
                    "Future Step": fstep,
                    "Projected Stock": max(0.0, current - rate * fstep),
                    "Reorder Point": rp,
                })

        if proj_rows:
            fig_proj = px.line(
                pd.DataFrame(proj_rows),
                x="Future Step",
                y="Projected Stock",
                color="SKU",
                markers=True,
                height=360,
                title="",
            )
            fig_proj.update_yaxes(rangemode="nonnegative")
            fig_proj.update_layout(margin=dict(t=10, b=0))
            st.plotly_chart(fig_proj, use_container_width=True)


# ======================================================
# LEDGER TAB — Hash visibility + tamper simulation
# ======================================================
with tab_ledger:
    if not wh.events:
        st.info("No events recorded yet.")
    else:
        # Passive tamper warning — fault is injected from the Dispute Simulation tab
        if _active_fault:
            st.warning(
                f"Tamper active at event index {_active_fault['index']}: quantity modified, "
                f"hash not updated. Chain is broken from this point. "
                f"Go to Dispute Simulation tab to reset."
            )

        # Validation button
        col_btn, col_status = st.columns([1, 3])
        with col_btn:
            run_val = st.button("Run Ledger Validation", use_container_width=True)

        if run_val:
            is_valid, first_mismatch = validate_ledger_detailed(display_events)
            if is_valid:
                col_status.markdown(
                    '<div style="background:#e8f5e9;border:1px solid #a5d6a7;border-radius:6px;'
                    'padding:7px 14px;font-size:0.875rem;line-height:1.4;">'
                    "✔ Ledger Verified: Yes — all hashes match.</div>",
                    unsafe_allow_html=True,
                )
            else:
                col_status.markdown(
                    f'<div style="background:#fdecea;border:1px solid #ef9a9a;border-radius:6px;'
                    f'padding:7px 14px;font-size:0.875rem;line-height:1.4;">'
                    f"✖ Ledger Verified: No — first mismatch at event index {first_mismatch}.</div>",
                    unsafe_allow_html=True,
                )

        # Build per-event validation table using display_events
        validation_rows = []
        prev_hash = "GENESIS"
        for i, e in enumerate(display_events):
            chain_ok_ev = e.prev_hash == prev_hash
            hash_ok_ev = e.compute_hash() == e.current_hash
            valid_ev = chain_ok_ev and hash_ok_ev
            validation_rows.append({
                "Index": i,
                "Type": e.event_type,
                "SKU": e.sku,
                "Qty": e.quantity,
                "Owner": e.owner_id,
                "Prev Hash": e.prev_hash[:14] + "…",
                "Curr Hash": e.current_hash[:14] + "…",
                "Status": "✔" if valid_ev else "✖",
            })
            prev_hash = e.current_hash

        ledger_df = pd.DataFrame(validation_rows)

        MAX_DISPLAY = 500
        full_len = len(validation_rows)

        if full_len > MAX_DISPLAY:
            tail_df = ledger_df.tail(MAX_DISPLAY)

            # If a tamper is active and its row is outside the tail window,
            # pin it at the very top so it's always visible (with its ✖ and red highlight).
            if _active_fault:
                fault_idx = _active_fault["index"]
                if fault_idx not in tail_df["Index"].values:
                    pinned = ledger_df[ledger_df["Index"] == fault_idx]
                    tail_df = pd.concat([pinned, tail_df], ignore_index=True)
                    st.caption(
                        f"⚠️ Tampered event (index {fault_idx}) pinned at top — "
                        f"also showing last {MAX_DISPLAY} of {full_len} events."
                    )
                else:
                    st.caption(
                        f"Showing last {MAX_DISPLAY} of {full_len} events for display performance."
                    )
            else:
                st.caption(
                    f"Showing last {MAX_DISPLAY} of {full_len} events for display performance."
                )

            ledger_df = tail_df.reset_index(drop=True)

        def _highlight_invalid(row):
            color = "#fdecea" if row["Status"] == "✖" else ""
            return [f"background-color: {color}"] * len(row)

        st.dataframe(
            ledger_df.style.apply(_highlight_invalid, axis=1).hide(axis="index"),
            use_container_width=True,
        )


# ======================================================
# IOT TAB — Simulated cold-chain sensor monitor
# ======================================================
with tab_iot:
    st.markdown("### IoT Sensor Monitor")
    st.caption(
        "Simulated temperature and humidity readings per batch on the shelf. "
        "Readings drift as batches age — breaches flag stock at spoilage risk."
    )

    # Thresholds (ambient storage: 15–25 °C, 40–70 % RH)
    TEMP_WARNING  = 22.0
    TEMP_BREACH   = 25.0
    HUMID_WARNING = 65.0
    HUMID_BREACH  = 72.0

    def _sensor(prefix, sku, step, base, spread, age_drift, age_days):
        """Deterministic sensor reading: same batch always returns the same value."""
        seed = int(hashlib.md5(f"{prefix}-{sku}-{step}".encode()).hexdigest()[:8], 16)
        noise = (seed % 1000) / 1000.0 * spread
        return round(base + noise + age_drift * age_days, 1)

    sensor_rows = []
    for s in filtered_skus:
        for batch_num, b in enumerate(s.batches, start=1):
            age = int((wh.total_steps - b["step"]) * days_per_step)
            temp  = _sensor("temp", s.sku, b["step"], base=16.0, spread=6.0,  age_drift=0.30, age_days=age)
            humid = _sensor("hum",  s.sku, b["step"], base=42.0, spread=22.0, age_drift=0.24, age_days=age)

            if temp >= TEMP_BREACH or humid >= HUMID_BREACH:
                status = "🔴 Breach"
            elif temp >= TEMP_WARNING or humid >= HUMID_WARNING:
                status = "🟡 Warning"
            else:
                status = "🟢 OK"

            sensor_rows.append({
                "SKU": s.sku,
                "Batch #": batch_num,
                "Units": b["qty"],
                "Age (d)": age,
                "Temp (°C)": temp,
                "Humidity (%)": humid,
                "Status": status,
            })

    if not sensor_rows:
        st.info("No batches on shelf. Run a simulation first.")
    else:
        sensor_df = pd.DataFrame(sensor_rows)

        breach_count  = (sensor_df["Status"] == "🔴 Breach").sum()
        warning_count = (sensor_df["Status"] == "🟡 Warning").sum()
        ok_count      = (sensor_df["Status"] == "🟢 OK").sum()

        a1, a2, a3 = st.columns(3)
        a1.metric("🔴 Breaches", breach_count)
        a2.metric("🟡 Warnings", warning_count)
        a3.metric("🟢 OK", ok_count)

        if breach_count > 0:
            st.error(f"{breach_count} batch(es) exceeding storage thresholds — review immediately.")
        elif warning_count > 0:
            st.warning(f"{warning_count} batch(es) approaching threshold limits.")
        else:
            st.success("All batches within acceptable temperature and humidity ranges.")

        st.markdown("---")

        col_sensor_tbl, col_sensor_chart = st.columns([1, 1], gap="large")

        with col_sensor_tbl:
            st.markdown("**Batch Sensor Readings**")

            def _sensor_row_bg(row):
                s = str(row["Status"])
                if "Breach" in s:
                    return ["background-color: #fdecea"] * len(row)
                elif "Warning" in s:
                    return ["background-color: #fff8e1"] * len(row)
                return [""] * len(row)

            st.dataframe(
                sensor_df.style.apply(_sensor_row_bg, axis=1).hide(axis="index"),
                use_container_width=True,
                height=420,
            )

        with col_sensor_chart:
            st.markdown("**Temperature vs Batch Age**")
            fig_iot = px.scatter(
                sensor_df,
                x="Age (d)",
                y="Temp (°C)",
                color="SKU",
                size="Units",
                hover_data=["Batch #", "Humidity (%)", "Status"],
                height=420,
            )
            fig_iot.add_hline(
                y=TEMP_BREACH,
                line_dash="dash", line_color="#ef5350",
                annotation_text=f"breach >{TEMP_BREACH}°C",
                annotation_position="top right",
            )
            fig_iot.add_hline(
                y=TEMP_WARNING,
                line_dash="dot", line_color="#ffa726",
                annotation_text=f"warning >{TEMP_WARNING}°C",
                annotation_position="top right",
            )
            fig_iot.update_layout(margin=dict(t=20, b=0))
            st.plotly_chart(fig_iot, use_container_width=True)


# ======================================================
# PERFORMANCE TAB
# ======================================================
with tab_performance:
    st.markdown("### Scalability Benchmark: How Fast Does the System Scale?")

    with st.expander("What are we measuring here?", expanded=False):
        st.markdown(
            """
**Event Replay (ms)** — how long it takes to reconstruct current stock levels by reading
the full event ledger from the beginning, with no stored snapshot.
Every ITEM_IN and ITEM_OUT is replayed in order to arrive at the present state.
This answers: *"Is replay-from-scratch fast enough for real-world ledger sizes?"*

**Hash Validation (ms)** — how long it takes to walk every event in the ledger and
re-verify its SHA-256 hash against its predecessor.
A broken link anywhere in the chain means a record was silently modified.
This answers: *"Can we detect tampering across tens of thousands of records in reasonable time?"*

Synthetic event logs are used so the live warehouse ledger is never touched.
Each size is tested five times and the average is shown.
            """
        )

    EVENT_COUNTS = [1_000, 5_000, 10_000, 50_000]

    if st.button("Run Benchmark", use_container_width=False):
        with st.spinner("Running benchmark — this may take a few seconds for 50 000 events..."):
            bench_results = benchmark_replay(EVENT_COUNTS)

        bench_df = pd.DataFrame(bench_results)

        # Rename columns to plain English for display
        bench_df_display = bench_df.rename(columns={
            "Event Count": "Ledger Size (events)",
            "Replay Time (ms)": "Event Replay (ms)",
            "Validation Time (ms)": "Hash Validation (ms)",
        })

        st.dataframe(bench_df_display, use_container_width=True)

        fig_bench = px.line(
            bench_df_display,
            x="Ledger Size (events)",
            y=["Event Replay (ms)", "Hash Validation (ms)"],
            markers=True,
            title="How replay and hash-validation time scale with ledger size",
            labels={"value": "Time (ms)", "variable": "Operation"},
        )
        st.plotly_chart(fig_bench, use_container_width=True)

        st.download_button(
            label="Export Results (CSV)",
            data=bench_df_display.to_csv(index=False),
            file_name="benchmark_results.csv",
            mime="text/csv",
        )


# ======================================================
# DISPUTE SIMULATION TAB — Auditor investigation workflow
# ======================================================
with tab_dispute:
    st.markdown("### Dispute Investigation")

    if not wh.events:
        st.info("Run a simulation first to generate events.")
    else:
        # ── Top controls row ──────────────────────────────
        ctrl_left, ctrl_right = st.columns([1, 1])
        with ctrl_left:
            selected_sku = st.selectbox("SKU under dispute", list(wh.skus.keys()))
        with ctrl_right:
            actual_stock = display_replayed_stock.get(selected_sku, 0)
            claimed_stock = st.number_input(
                "Claimed / expected quantity",
                min_value=0,
                value=actual_stock,
            )

        # ── Discrepancy metrics ───────────────────────────
        m1, m2, m3 = st.columns(3)
        m1.metric("Ledger Replay Result", actual_stock)
        m2.metric("Claimed Quantity", int(claimed_stock))
        m3.metric("Discrepancy", int(claimed_stock) - actual_stock, delta_color="inverse")

        # ── Status banner ─────────────────────────────────
        if actual_stock != int(claimed_stock):
            st.warning(
                f"Discrepancy of {abs(int(claimed_stock) - actual_stock)} units detected. "
                f"Trace the event trail below to find where it diverges."
            )
        elif _active_fault:
            st.warning(
                f"Tamper active at event index {_active_fault['index']}. "
                f"Run Hash Verification below to detect it."
            )
        else:
            st.success(
                "No discrepancy. Adjust the claimed quantity above, "
                "or inject a tamper below to simulate a dispute."
            )

        st.markdown("---")

        # ── Event trail + chart side by side ──────────────
        st.markdown("#### Event Trail")

        sku_events = [(i, e) for i, e in enumerate(display_events) if e.sku == selected_sku]

        event_type_filter = st.multiselect(
            "Filter by type",
            options=["ITEM_IN", "inbound", "ITEM_OUT", "outbound"],
            default=["ITEM_IN", "inbound", "ITEM_OUT", "outbound"],
        )

        # Build running balance and chart data in one pass
        running_balance = 0
        history_rows = []
        chart_rows = []
        for i, e in sku_events:
            if e.event_type in ("ITEM_IN", "inbound"):
                running_balance += e.quantity
            elif e.event_type in ("ITEM_OUT", "outbound"):
                running_balance = max(0, running_balance - e.quantity)

            chart_rows.append({"Event": i, "Stock": running_balance})

            if not event_type_filter or e.event_type in event_type_filter:
                direction = (
                    f"+{e.quantity}" if e.event_type in ("ITEM_IN", "inbound")
                    else f"-{e.quantity}" if e.event_type in ("ITEM_OUT", "outbound")
                    else "—"
                )
                history_rows.append({
                    "Index": i,
                    "Type": e.event_type,
                    "Change": direction,
                    "Balance": running_balance,
                    "Hash": e.current_hash[:12] + "…",
                })

        col_table, col_chart = st.columns([2, 3])

        with col_table:
            st.caption(f"{len(sku_events)} events · {len(history_rows)} shown after filter")
            if history_rows:
                _fault_row_idx = _active_fault["index"] if _active_fault else None

                def _highlight_tampered(row):
                    color = (
                        "#fdecea"
                        if _fault_row_idx is not None and row["Index"] == _fault_row_idx
                        else ""
                    )
                    return [f"background-color: {color}"] * len(row)

                st.dataframe(
                    pd.DataFrame(history_rows).style.apply(_highlight_tampered, axis=1),
                    use_container_width=True,
                    height=370,
                )
            else:
                st.info("No events match the selected filter.")

        with col_chart:
            if chart_rows:
                # Build the clean (untampered) stock history from wh.events
                clean_balance = 0
                clean_chart_rows = []
                for i, e in enumerate(wh.events):
                    if e.sku == selected_sku:
                        if e.event_type in ("ITEM_IN", "inbound"):
                            clean_balance += e.quantity
                        elif e.event_type in ("ITEM_OUT", "outbound"):
                            clean_balance = max(0, clean_balance - e.quantity)
                        clean_chart_rows.append({"Event": i, "Stock": clean_balance})

                fig_disp = go.Figure()

                # Always show the clean ledger line
                fig_disp.add_trace(go.Scatter(
                    x=[r["Event"] for r in clean_chart_rows],
                    y=[r["Stock"] for r in clean_chart_rows],
                    mode="lines+markers",
                    name="Clean ledger",
                    line=dict(color="#42a5f5", width=2),
                ))

                # If tamper is active, overlay the tampered replay as a red dashed line
                if _active_fault:
                    fig_disp.add_trace(go.Scatter(
                        x=[r["Event"] for r in chart_rows],
                        y=[r["Stock"] for r in chart_rows],
                        mode="lines+markers",
                        name="Tampered replay",
                        line=dict(color="#ef5350", width=2, dash="dash"),
                    ))
                    # Vertical marker at the tamper injection point
                    fig_disp.add_vline(
                        x=_active_fault["index"],
                        line_dash="dot",
                        line_color="#ef5350",
                        annotation_text="tamper injected",
                        annotation_position="top",
                    )

                fig_disp.update_layout(
                    title=(
                        f"{selected_sku} — clean vs tampered replay"
                        if _active_fault else
                        f"{selected_sku} — stock level from event replay"
                    ),
                    yaxis_title="Stock",
                    xaxis_title="Event index",
                    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                    height=370,
                    margin=dict(t=60, b=0),
                )
                fig_disp.update_yaxes(rangemode="nonnegative")
                st.plotly_chart(fig_disp, use_container_width=True)

        st.markdown("---")

        # ── Tamper simulation + Hash verification side by side ──
        col_tamper, col_verify = st.columns([1, 1])

        with col_tamper:
            st.markdown("**Tamper Simulation**")
            st.caption(
                "Simulates a silent record modification — hash is NOT recomputed, "
                "so the chain breaks. Reflected in both this tab and the Ledger tab."
            )

            # SKU selector — filter events to that SKU, then pick one
            tamper_sku = st.selectbox(
                "SKU to tamper",
                list(wh.skus.keys()),
                key="tamper_sku_select",
            )
            sku_tamper_events = [
                (i, e) for i, e in enumerate(wh.events) if e.sku == tamper_sku
            ]

            if sku_tamper_events:
                event_options = {
                    f"Event {i} — {e.event_type}  qty {e.quantity}": i
                    for i, e in sku_tamper_events
                }
                selected_event_label = st.selectbox(
                    "Select event to tamper",
                    list(event_options.keys()),
                    key="tamper_event_select",
                )
                selected_event_idx = event_options[selected_event_label]
                te = wh.events[selected_event_idx]

                t1, t2 = st.columns(2)
                t1.metric("Type", te.event_type)
                t2.metric("Current Qty", te.quantity)

                new_qty = st.number_input(
                    "New quantity (tampered value)",
                    min_value=0,
                    value=te.quantity * 3 + 5,
                    key="tamper_new_qty",
                )
                if st.button("Inject Tamper", use_container_width=True):
                    st.session_state.ledger_fault = {
                        "index": selected_event_idx,
                        "modified_qty": int(new_qty),
                    }
                    st.rerun()  # force immediate re-render so tamper is visible at once
            else:
                st.caption("No events for this SKU yet. Run a simulation first.")

            if _active_fault:
                st.warning(f"Active tamper at event index {_active_fault['index']}.")
                if st.button("Reset Tamper", use_container_width=True):
                    st.session_state.ledger_fault = None
                    st.rerun()

        with col_verify:
            st.markdown("**Hash Integrity Verification**")
            st.caption(
                "Recomputes every hash in the full ledger sequentially. "
                "If any record was silently modified, the chain breaks and "
                "the first mismatched event is identified."
            )
            if st.button("Run Hash Verification", use_container_width=True):
                is_v, first_m = validate_ledger_detailed(display_events)
                if is_v:
                    st.success("Chain verified — no tampering detected across the full ledger.")
                else:
                    st.error(
                        f"Tampering detected: first broken link at event index {first_m}. "
                        f"This record and all subsequent ones cannot be trusted."
                    )

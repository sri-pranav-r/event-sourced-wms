import random
import time
from models import WarehouseState, SKUState, InventoryEvent


# ------------------------------------------------------
# State initialization
# ------------------------------------------------------
def init_state(session_state):
    if "warehouse" not in session_state:
        session_state.warehouse = WarehouseState()
        _seed_skus(session_state.warehouse)


def reset_state(session_state):
    session_state.warehouse = WarehouseState()
    _seed_skus(session_state.warehouse)


# ------------------------------------------------------
# SKU seeding
# ------------------------------------------------------
def _seed_skus(wh: WarehouseState):
    skus = [
        ("A101", "Widget Alpha", "Shelf S1", 25, 20, 100, "Company_A"),
        ("B205", "Widget Beta", "Shelf S2", 20, 15, 80, "Company_A"),
        ("C309", "Widget Gamma", "Shelf S3", 30, 30, 120, "Company_B"),
        ("D412", "Widget Delta", "Shelf S4", 15, 10, 60, "Company_B"),
        ("E518", "Widget Epsilon", "Shelf S5", 10, 8, 150, "Company_B"),
    ]

    for sku, name, loc, stock, rp, val, owner in skus:
        # Start at zero stock with an empty batch queue.
        # Every unit on the shelf must arrive via a simulated inbound event —
        # the ledger is the complete and only source of truth from the first event.
        wh.skus[sku] = SKUState(
            sku=sku,
            name=name,
            location=loc,
            stock=0,
            reorder_point=rp,
            unit_value=val,
            owner_id=owner,
            batches=[],
        )

    wh.fg_history.append(0)


# ------------------------------------------------------
# Core simulation loop
# ------------------------------------------------------
def run_simulation_step(
    session_state,
    steps,
    events_per_step,
    inbound_fraction,
    demand_volatility,
):
    wh = session_state.warehouse

    for _ in range(steps):
        wh.total_steps += 1

        for _ in range(events_per_step):
            _generate_event(wh, inbound_fraction, demand_volatility)

        wh.fg_history.append(sum(s.stock for s in wh.skus.values()))


# ------------------------------------------------------
# Event generation (authoritative + observational)
# ------------------------------------------------------
def _append_event(wh: WarehouseState, event: InventoryEvent):
    if wh.events:
        event.prev_hash = wh.events[-1].current_hash
    else:
        event.prev_hash = "GENESIS"

    event.finalize()
    wh.events.append(event)


def _generate_event(wh, inbound_fraction, demand_volatility):
    sku = random.choice(list(wh.skus.values()))
    inbound = random.random() < inbound_fraction

    qty = max(
        1,
        int(
            random.randint(1, 5)
            * (1 + random.uniform(-demand_volatility, demand_volatility))
        ),
    )

    # ------------------------------
    # Authoritative inventory events
    # ------------------------------
    if inbound:
        sku.stock += qty
        etype = "inbound"
        # Each inbound shipment becomes a new batch — its age is tracked from
        # the current simulation step, independent of all other batches.
        sku.batches.append({"qty": qty, "step": wh.total_steps})

    else:
        if sku.stock == 0:
            return  # no outbound event if no stock

        # Consume exactly what is available if demand exceeds stock.
        actual_qty = min(qty, sku.stock)
        sku.stock -= actual_qty
        etype = "outbound"

        # FIFO: deplete the oldest batch first, then move to the next.
        remaining = actual_qty
        while remaining > 0 and sku.batches:
            if sku.batches[0]["qty"] <= remaining:
                remaining -= sku.batches[0]["qty"]
                sku.batches.pop(0)
            else:
                sku.batches[0]["qty"] -= remaining
                remaining = 0

        # Use the FIFO-adjusted quantity for the ledger event.
        qty = actual_qty

    inventory_event = InventoryEvent(
        timestamp=time.time(),
        sku=sku.sku,
        quantity=qty,
        event_type=etype,
        owner_id=sku.owner_id,
    )
    _append_event(wh, inventory_event)

    # ---------------------------------
    # Observational sensor event (optional)
    # ---------------------------------
    if random.random() < 0.1:
        sensor_event = InventoryEvent(
            timestamp=time.time(),
            sku="N/A",
            quantity=0,
            event_type="SENSOR_UPDATE",
            owner_id=sku.owner_id,
        )
        _append_event(wh, sensor_event)


# ------------------------------------------------------
# Quick scenarios
# ------------------------------------------------------
def simulate_inbound_surge(session_state):
    run_simulation_step(session_state, 3, 6, 1.0, 0.0)


def simulate_outbound_surge(session_state):
    run_simulation_step(session_state, 3, 6, 0.0, 0.4)


def simulate_stabilized_flow(session_state):
    run_simulation_step(session_state, 3, 4, 0.5, 0.1)

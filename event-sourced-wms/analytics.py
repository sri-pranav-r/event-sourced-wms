from collections import defaultdict
from models import InventoryEvent


def compute_kpis(warehouse):
    """
    Compute basic warehouse KPIs from reconstructed state.
    """
    return {
        "total_skus": len(warehouse.skus),
        "total_units": sum(s.stock for s in warehouse.skus.values()),
        "stockouts": sum(1 for s in warehouse.skus.values() if s.stock == 0),
    }


def compute_abc_classification(warehouse):
    """
    Compute ABC classification based on outbound value contribution.
    Operates purely on event history (authoritative events only).
    """
    value_by_sku = defaultdict(float)

    for e in warehouse.events:
        # 🔑 Authoritative outbound events only
        if e.event_type in ("outbound", "ITEM_OUT"):
            sku_state = warehouse.skus.get(e.sku)
            if sku_state:
                value_by_sku[e.sku] += e.quantity * sku_state.unit_value

    total_value = sum(value_by_sku.values())
    if total_value == 0:
        return {}

    sorted_items = sorted(value_by_sku.items(), key=lambda x: x[1], reverse=True)

    cumulative = 0
    abc = {}
    for sku, value in sorted_items:
        cumulative += value
        ratio = cumulative / total_value
        abc[sku] = "A" if ratio <= 0.7 else "B" if ratio <= 0.9 else "C"

    return abc


# 🔑 NEW — required for Section V.A (Event Immutability and Validation)
def validate_ledger(event_ledger):
    """
    Validate hash-chain integrity of the event ledger.
    Returns False if any tampering or inconsistency is detected.
    """
    previous_hash = "GENESIS"

    for event in event_ledger:
        # Check chain linkage
        if event.prev_hash != previous_hash:
            return False

        # Recompute hash and compare
        recomputed_hash = event.compute_hash()
        if recomputed_hash != event.current_hash:
            return False

        previous_hash = event.current_hash

    return True


def reconstruct_inventory_from_events(warehouse):
    """
    Derive current stock levels by replaying the full event ledger from inception.
    Starts from zero and applies all ITEM_IN / inbound increments and
    ITEM_OUT / outbound decrements in recorded order.
    Sensor events are ignored.
    Returns a dict mapping SKU id -> reconstructed stock count.
    """
    stock = {sku_id: 0 for sku_id in warehouse.skus}
    for event in warehouse.events:
        if event.event_type in ("inbound", "ITEM_IN"):
            if event.sku in stock:
                stock[event.sku] += event.quantity
        elif event.event_type in ("outbound", "ITEM_OUT"):
            if event.sku in stock:
                stock[event.sku] = max(0, stock[event.sku] - event.quantity)
    return stock


def validate_ledger_detailed(event_ledger):
    """
    Validate hash-chain integrity and return the index of the first broken link.
    Returns (is_valid: bool, first_mismatch_index: int or None).
    """
    previous_hash = "GENESIS"
    for i, event in enumerate(event_ledger):
        if event.prev_hash != previous_hash:
            return False, i
        recomputed = event.compute_hash()
        if recomputed != event.current_hash:
            return False, i
        previous_hash = event.current_hash
    return True, None


def benchmark_replay(event_counts):
    """
    Benchmark inventory reconstruction and hash validation across synthetic event logs.
    Generates hash-chained event logs of the specified sizes, runs each test 5 times,
    and returns average times in milliseconds.
    The main warehouse ledger is never touched.
    """
    import time
    import random
    from types import SimpleNamespace

    RUNS = 5
    SYNTHETIC_SKUS = ["SKU_A", "SKU_B", "SKU_C", "SKU_D", "SKU_E"]
    results = []

    for n in event_counts:
        # Build a synthetic hash-chained event ledger of size n
        events = []
        prev_hash = "GENESIS"
        for i in range(n):
            event = InventoryEvent(
                timestamp=float(i),
                sku=random.choice(SYNTHETIC_SKUS),
                quantity=random.randint(1, 10),
                event_type=random.choice(["ITEM_IN", "ITEM_OUT"]),
                owner_id="Benchmark",
                prev_hash=prev_hash,
            )
            event.finalize()
            prev_hash = event.current_hash
            events.append(event)

        synthetic_wh = SimpleNamespace(
            skus={sku: None for sku in SYNTHETIC_SKUS},
            events=events,
        )

        # Measure replay time — 5 runs, report average
        replay_times = []
        for _ in range(RUNS):
            t0 = time.perf_counter()
            reconstruct_inventory_from_events(synthetic_wh)
            replay_times.append((time.perf_counter() - t0) * 1000)

        # Measure validation time — 5 runs, report average
        validation_times = []
        for _ in range(RUNS):
            t0 = time.perf_counter()
            validate_ledger(events)
            validation_times.append((time.perf_counter() - t0) * 1000)

        results.append({
            "Event Count": n,
            "Replay Time (ms)": round(sum(replay_times) / RUNS, 3),
            "Validation Time (ms)": round(sum(validation_times) / RUNS, 3),
        })

    return results

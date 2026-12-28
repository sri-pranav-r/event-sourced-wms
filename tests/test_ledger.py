"""The ledger is the source of truth: replay, FIFO batches, the hash chain and ABC classes."""
import random
from types import SimpleNamespace

import pytest

import analytics
import simulation


@pytest.fixture
def state():
    random.seed(7)
    s = SimpleNamespace()
    simulation.reset_state(s)
    return s


def run(state, steps=20, inbound=0.6):
    simulation.run_simulation_step(state, steps, 5, inbound, 0.2)
    return state.warehouse


def test_warehouse_starts_empty(state):
    wh = state.warehouse
    assert wh.events == []
    assert all(s.stock == 0 for s in wh.skus.values())


def test_replay_matches_live_stock(state):
    wh = run(state)
    assert analytics.reconstruct_inventory_from_events(wh) == {k: s.stock for k, s in wh.skus.items()}


def test_batches_add_up_to_stock_and_stay_in_arrival_order(state):
    wh = run(state)
    for s in wh.skus.values():
        assert sum(b["qty"] for b in s.batches) == s.stock
        assert [b["step"] for b in s.batches] == sorted(b["step"] for b in s.batches)


def test_outbound_never_takes_more_than_is_in_stock(state):
    simulation.simulate_inbound_surge(state)
    for _ in range(30):
        simulation.simulate_outbound_surge(state)
    assert all(s.stock == 0 and s.batches == [] for s in state.warehouse.skus.values())


def test_untouched_chain_is_valid(state):
    wh = run(state)
    assert analytics.validate_ledger(wh.events)
    assert analytics.validate_ledger_detailed(wh.events) == (True, None)


@pytest.mark.parametrize("index", [0, 10, -1])
def test_changing_an_event_breaks_the_chain_at_that_event(state, index):
    wh = run(state)
    wh.events[index].quantity += 1
    assert not analytics.validate_ledger(wh.events)
    assert analytics.validate_ledger_detailed(wh.events) == (False, index % len(wh.events))


def test_removing_an_event_breaks_the_chain(state):
    wh = run(state)
    del wh.events[5]
    assert analytics.validate_ledger_detailed(wh.events) == (False, 5)


def test_abc_needs_outbound_events(state):
    simulation.simulate_inbound_surge(state)
    assert analytics.compute_abc_classification(state.warehouse) == {}
    wh = run(state)
    assert set(analytics.compute_abc_classification(wh).values()) <= {"A", "B", "C"}


def test_benchmark_reports_each_size():
    rows = analytics.benchmark_replay([10, 50])
    assert [r["Event Count"] for r in rows] == [10, 50]

# Event-Sourced Warehouse Inventory Simulator

[![Tests](https://github.com/sri-pranav-r/event-sourced-wms/actions/workflows/tests.yml/badge.svg)](https://github.com/sri-pranav-r/event-sourced-wms/actions/workflows/tests.yml)

A prototype warehouse management system (WMS) that demonstrates event sourcing, FIFO batch aging, and tamper-evident audit trails using a SHA-256 hash chain.

Built as a research prototype to accompany the paper:

> **An Event-Sourced Warehouse Inventory Model with FIFO Aging and Tamper-Evident Audit Trails**
> R Sri Pranav, Prarthana Naik, Manasa Gajulapalle, Harshith Krishna Sastry, Prasanna Roy
> IEEE Access, 2026

![Inventory tab with stock, reorder status and batch age](docs/images/inventory.png)

## What It Does

Unlike traditional WMS systems that overwrite stock counts, this prototype records every inventory movement as an immutable event. Current stock levels are always derived by replaying the event ledger from the beginning, so the ledger is the single source of truth.

Key features:
- **Event sourcing**: stock is never stored directly; it is reconstructed by replaying `ITEM_IN` and `ITEM_OUT` events
- **SHA-256 hash chain**: each event stores the hash of the previous event, making any tampering detectable
- **FIFO batch aging**: each inbound shipment is tracked as a separate batch; outbound consumption depletes the oldest batch first
- **Multi-client isolation**: multiple logical clients share one ledger, each seeing only their own records via `owner_id` filtering
- **ABC classification**: derived directly from outbound event history, not static demand estimates
- **Dispute investigation**: tamper a historical event and visualise where the hash chain breaks
- **Forecast indicators**: runway analysis and 10-step stock trajectory projections from event history
- **IoT & Alerts**: simulated temperature and humidity indicators calculated from batch age. The occasional `SENSOR_UPDATE` events in the ledger never change stock.
- **Benchmark**: replay and hash validation performance across ledger sizes of 1k–50k events

## Project Structure

```
event-sourced-wms/
├── app.py          # Streamlit UI: all dashboard tabs and visualisations
├── simulation.py   # Simulation engine: event generation, FIFO logic, scenarios
├── analytics.py    # Ledger replay, hash validation, ABC classification, benchmarking
├── models.py       # Data classes: InventoryEvent, SKUState, WarehouseState
├── tests/          # Ledger, FIFO, hash-chain and dashboard tests
├── docs/images/    # Screenshots
├── requirements.txt
└── requirements-dev.txt
```

## Getting Started

### Prerequisites
- Python 3.10 or later

### Installation

```bash
git clone https://github.com/sri-pranav-r/event-sourced-wms.git
cd event-sourced-wms
pip install -r requirements.txt
```

### Running the App

```bash
streamlit run app.py
```

The dashboard will open in your browser at `http://localhost:8501`.

## How to Use

1. **Run Simulation**: use the sidebar controls to step through the simulation manually or run predefined scenarios (Inbound Surge, Outbound Surge, Stabilised Flow)
2. **Inventory tab**: view current stock, FIFO batch detail, ABC classification, and aging metrics
3. **Ledger tab**: inspect the full event log and validate the hash chain
4. **Forecasts tab**: see runway analysis and projected stock trajectories per SKU
5. **IoT & Alerts tab**: view simulated environmental indicators derived from batch metadata
6. **Dispute tab**: inject a tamper event, re-validate, and see the broken chain highlighted

![Ledger tab with event types and hashes](docs/images/ledger.png)

## Tests

```bash
pip install -r requirements-dev.txt
ruff check .
python -m pytest -q
```

## Design Notes

- The warehouse starts with zero stock. Every unit on the shelf arrives via a simulated `ITEM_IN` event. There are no seed or genesis events.
- Inventory state is never persisted between replays. `reconstruct_inventory_from_events()` replays the full ledger each time a query is made.
- The hash chain uses SHA-256. Each event hashes its own content plus the previous event's hash, making the chain tamper-evident but not tamper-proof: a sufficiently motivated attacker with write access could recompute all hashes. The design is appropriate for audit and discrepancy detection, not cryptographic security.
- All experiments were run in a single Python process with in-memory state. This is a research prototype, not a production system.

## License

MIT. See [LICENSE](LICENSE).

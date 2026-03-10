from dataclasses import dataclass, field
from typing import Dict, List
import time
import hashlib
import json


def _compute_hash(payload: dict) -> str:
    """
    Deterministically compute a SHA-256 hash for an event payload.
    """
    payload_str = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(payload_str.encode("utf-8")).hexdigest()


@dataclass
class InventoryEvent:
    timestamp: float
    sku: str
    quantity: int
    event_type: str      # ITEM_IN | ITEM_OUT | SENSOR_UPDATE
    owner_id: str

    # 🔑 NEW (hash-chain fields)
    prev_hash: str = ""
    current_hash: str = ""

    def compute_hash(self) -> str:
        """
        Compute the hash of this event, including the previous hash.
        """
        payload = {
            "timestamp": self.timestamp,
            "sku": self.sku,
            "quantity": self.quantity,
            "event_type": self.event_type,
            "owner_id": self.owner_id,
            "prev_hash": self.prev_hash,
        }
        return _compute_hash(payload)

    def finalize(self):
        """
        Freeze the event by computing and storing its hash.
        """
        self.current_hash = self.compute_hash()


@dataclass
class SKUState:
    sku: str
    name: str
    location: str
    stock: int
    reorder_point: int
    unit_value: float
    owner_id: str

    # 🔑 FIFO batch queue for per-batch aging.
    # Each entry: {"qty": int, "step": int} — oldest batch is at index 0.
    # Inbound appends to the back; outbound consumes from the front.
    batches: list = field(default_factory=list)


@dataclass
class WarehouseState:
    skus: Dict[str, SKUState] = field(default_factory=dict)
    events: List[InventoryEvent] = field(default_factory=list)
    total_steps: int = 0
    fg_history: List[int] = field(default_factory=list)

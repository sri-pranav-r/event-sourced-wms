"""The dashboard renders with no data and after each quick scenario."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def test_dashboard_renders_before_and_after_scenarios():
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    for label in ("Inbound Surge", "Stabilized Flow", "Outbound Surge", "Reset Simulation"):
        next(b for b in at.button if b.label == label).click()
        at.run()
        assert not at.exception, (label, [e.value for e in at.exception])

"""The dashboard's committed network layouts must match the simulation's generator.

Regenerate after changing the generator or the scenarios' network:
    python -m traffic_simulation.layout --scenario medium --output apps/frontend/src/data/networks/corridor-3.json
    python -m traffic_simulation.layout --rows 3 --columns 4 --output apps/frontend/src/data/networks/grid-3x4.json
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

traffic_simulation = pytest.importorskip("traffic_simulation")
from traffic_simulation.network import NetworkSpec, layout  # noqa: E402
from traffic_simulation.scenario import available_scenarios, load_scenario  # noqa: E402

NETWORKS = Path(__file__).resolve().parents[1] / "apps" / "frontend" / "src" / "data" / "networks"


def committed(name):
    return json.loads((NETWORKS / name).read_text(encoding="utf-8"))


def test_corridor_layout_is_the_scenarios_network():
    specs = {load_scenario(name).network for name in available_scenarios()}
    assert len(specs) == 1, "the dashboard draws one corridor; scenarios now use several networks"
    assert committed("corridor-3.json") == layout(specs.pop())


def test_grid_preview_layout_is_current():
    assert committed("grid-3x4.json") == layout(NetworkSpec(id="grid-3x4", rows=3, columns=4))

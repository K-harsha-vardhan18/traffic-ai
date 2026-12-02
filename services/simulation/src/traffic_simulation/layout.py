"""Write the drawing layout of a generated network as JSON (used by the dashboard).

    python -m traffic_simulation.layout --scenario medium --output network.json
    python -m traffic_simulation.layout --rows 3 --columns 4 --id grid-3x4 --output grid.json
"""
import argparse
import json
from pathlib import Path

from .network import NetworkSpec, layout
from .scenario import available_scenarios, load_scenario


def write_layout(spec: NetworkSpec, path: Path) -> None:
    path.write_text(json.dumps(layout(spec), indent=2) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--scenario", choices=available_scenarios(), help="use this scenario's network")
    source.add_argument("--rows", type=int, help="grid rows (with --columns)")
    parser.add_argument("--columns", type=int)
    parser.add_argument("--id", default=None, help="network id for --rows/--columns")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.scenario:
        spec = load_scenario(args.scenario).network
    else:
        if args.columns is None:
            parser.error("--rows needs --columns")
        spec = NetworkSpec(id=args.id or f"grid-{args.rows}x{args.columns}", rows=args.rows, columns=args.columns)
    write_layout(spec, args.output)
    print(f"{spec.id}: {spec.junction_count} signalized junctions -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

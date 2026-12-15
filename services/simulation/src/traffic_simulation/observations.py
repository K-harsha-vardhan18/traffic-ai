"""Map only approved v1 fields; diagnostic measurements stay separate."""
import json
from pathlib import Path
from uuid import UUID, uuid5


def repository_root():
    for parent in Path(__file__).resolve().parents:
        if (parent / "packages/contracts/schemas/TrafficObservation.schema.json").is_file():
            return parent
    raise FileNotFoundError("Run from an editable repository install or supply --schema")


def validator(schema_path=None):
    from jsonschema import Draft202012Validator, FormatChecker
    path = schema_path or repository_root() / "packages/contracts/schemas/TrafficObservation.schema.json"
    schema = json.loads(Path(path).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker()).validate


def contract_validator(name, check):
    """Checks a payload against the shared schema ``name`` and then its domain rules ``check``."""
    schema = validator(repository_root() / f"packages/contracts/schemas/{name}.schema.json")

    def validate(payload):
        schema(payload)
        check(payload)
    return validate


def observation(run_id, step, time, interval, lane, intersection, values):
    count = values["vehicle_count"]
    queue = values["queue_length_vehicles"]
    if queue > count:
        raise ValueError("queue exceeds lane vehicle count")
    return {
        "schema_version": "1.0.0", "run_id": str(UUID(str(run_id))),
        "observation_id": str(uuid5(UUID(str(run_id)), f"{step}:{lane}")),
        "intersection_id": intersection, "lane_id": lane,
        "simulation_time_s": time, "interval_s": interval,
        "vehicle_count": count, "queue_length_vehicles": queue,
        "mean_speed_mps": max(0.0, values["mean_speed_mps"]) if count else 0.0,
    }

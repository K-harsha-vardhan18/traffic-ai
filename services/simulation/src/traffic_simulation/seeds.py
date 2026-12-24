"""The train / tuning / test seed split for generated scenarios (decision 0012).

This is the only place the split is defined. Nothing may be trained, tuned or selected on a
test seed: test seeds are for final results only.
"""
from __future__ import annotations

SPLITS: dict[str, range] = {
    "train": range(1001, 1031),     # 30 seeds: fitting models
    "tuning": range(2001, 2011),    # 10 seeds: model selection, controller parameters
    "test": range(9001, 9021),      # 20 seeds: final results only
    "game": range(5001, 6000),      # rounds 1-999 of "Beat the AI" (decision 0027): never for models or results
}
UNASSIGNED = "unassigned"
DEVELOPMENT = ("train", "tuning")   # splits that models and parameters may be built from


class HeldOutSeedError(ValueError):
    """A seed was about to be used for training or tuning although it must not be."""


def seeds(split: str) -> list[int]:
    if split not in SPLITS:
        raise ValueError(f"split must be one of {sorted(SPLITS)}, not {split!r}")
    return list(SPLITS[split])


def _require(values, allowed: tuple[str, ...]) -> None:
    refused = sorted({f"{seed} ({split_of(seed)})" for seed in values if split_of(seed) not in allowed})
    if refused:
        names = " and ".join({"train": "training"}.get(split, split) for split in allowed)
        raise HeldOutSeedError(f"only {names} seeds may be used here, not {', '.join(refused)}")


def require_development(values) -> None:
    """Refuse every seed that is not a training or tuning seed (change 3, decision 0016)."""
    _require(values, DEVELOPMENT)


def require_training(values) -> None:
    """Refuse every seed that models may not be fitted on (change 3, decision 0017)."""
    _require(values, ("train",))


def require_test(values) -> None:
    """For the final test only: refuse every seed that is not a test seed (decision 0017)."""
    _require(values, ("test",))


def split_of(seed: int) -> str:
    """The split a seed belongs to, or ``unassigned`` (for example the demo seed 42)."""
    return next((name for name, members in SPLITS.items() if seed in members), UNASSIGNED)

"""Tables, verdicts and charts of the experiment comparison, written automatically (decision 0026).

Everything here works on finished runs (``compare.run_once`` results with ``scenario_id``) and never
simulates, so a report can be rebuilt after the final run without touching the test seeds again.

Each controller's own 95% interval mostly shows how much the seeds differ in traffic. Whether one
controller beats another is read from differences paired by seed (the same cars on both sides), so the
delay chart shows means only and the paired chart carries the intervals.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import html
import math
import statistics
from typing import Any

from .compare import mean_and_interval, summarize

SUBJECT = "predictive"            # the controller the experiment is about
MODEL_ORDER = ("Krauss", "IDM")
SERIES = ("--series-1", "--series-2", "--series-3")
BETTER, WORSE, UNCLEAR = "better", "worse", "no clear difference"


# ---------------------------------------------------------------- numbers
def verdict(mean: float, interval: float | None) -> str:
    """Of a difference "subject minus other" in delay: better only if the whole 95% interval is below 0."""
    if interval is None:
        return UNCLEAR
    if mean + interval < 0:
        return BETTER
    if mean - interval > 0:
        return WORSE
    return UNCLEAR


def paired(own: Mapping[int, float], other: Mapping[int, float]) -> dict[str, Any]:
    """``own`` minus ``other``, seed by seed (both must have the same seeds)."""
    if set(own) != set(other):
        raise ValueError("paired differences need the same seeds on both sides")
    mean, interval = mean_and_interval([own[seed] - other[seed] for seed in sorted(own)])
    return {"mean_s": round(mean, 2), "interval_s": None if interval is None else round(interval, 2),
            "better_on_seeds": sum(own[seed] < other[seed] for seed in own), "seeds": len(own),
            "verdict": verdict(mean, interval)}


def group(runs: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, list[Mapping[str, Any]]]]:
    """scenario -> driving model -> runs, in the order first seen."""
    result: dict[str, dict[str, list]] = {}
    for run in runs:
        result.setdefault(run["scenario_id"], {}).setdefault(run.get("car_following", MODEL_ORDER[0]), []).append(run)
    return {scenario: dict(sorted(models.items(), key=lambda kv: _model_rank(kv[0]))) for scenario, models in result.items()}


def _model_rank(name: str) -> tuple[int, str]:
    return (MODEL_ORDER.index(name) if name in MODEL_ORDER else len(MODEL_ORDER), name)


def analyse(runs: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    """Per scenario and driving model: compare's summary rows, ranks and the subject against every other controller."""
    result = {}
    for scenario, models in group(runs).items():
        result[scenario] = {}
        for model, own in models.items():
            rows = summarize(list(own))
            delays = {}
            for run in own:
                delays.setdefault(run["controller"], {})[run["seed"]] = run["mean_delay_s"]
            versus = {name: paired(delays[SUBJECT], delays[name]) for name in delays if name != SUBJECT} if SUBJECT in delays else {}
            decision = [run["decision_ms"] for run in own if run["controller"] == SUBJECT and run.get("decision_ms")]
            result[scenario][model] = {
                "seeds": sorted({run["seed"] for run in own}), "rows": rows,
                "rank": {row["controller"]: i + 1 for i, row in enumerate(rows)},
                "subject_vs": dict(sorted(versus.items(), key=lambda kv: kv[1]["mean_s"])),
                "subject_decision_ms": decision_time(decision)}
    return result


# A "decision" longer than this is not time spent deciding: the process was stopped (the computer slept).
PAUSE_MS = 60_000


def decision_time(decision: Sequence[Mapping[str, float]]) -> dict[str, Any] | None:
    """The subject's time per decision over its runs: the median run, so one stopped run does not swamp it."""
    if not decision:
        return None
    unpaused = [d["longest"] for d in decision if d["longest"] <= PAUSE_MS]
    return {"runs": len(decision), "median_mean": round(statistics.median(d["mean"] for d in decision), 1),
            "median_p99": round(statistics.median(d["p99"] for d in decision), 1),
            "paused_runs": len(decision) - len(unpaused), "longest_unpaused": max(unpaused) if unpaused else None}


def rank_changes(analysis: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """Per scenario with two or more driving models: every controller whose rank is not the same under all of them."""
    changes = {}
    for scenario, models in analysis.items():
        if len(models) < 2:
            continue
        names = list(next(iter(models.values()))["rank"])
        changes[scenario] = [{"controller": name, "ranks": {model: models[model]["rank"].get(name) for model in models}}
                             for name in names if len({models[model]["rank"].get(name) for model in models}) > 1]
    return changes


def not_winning(analysis: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> list[dict[str, Any]]:
    """Every scenario, model and controller the subject does not clearly beat, worst first."""
    cases = [{"scenario": scenario, "car_following": model, "controller": name, **difference}
             for scenario, models in analysis.items() for model, part in models.items()
             for name, difference in part["subject_vs"].items() if difference["verdict"] != BETTER]
    return sorted(cases, key=lambda case: -case["mean_s"])


# ---------------------------------------------------------------- charts
STYLE = """<style>
svg{--surface:#ffffff;--ink:#191919;--ink-2:#666666;--grid:#e7e7e7;--axis:#c2c2c2;
--series-1:#257de0;--series-2:#f47230;--series-3:#00b894;font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
@media (prefers-color-scheme:dark){svg{--surface:#191919;--ink:#efefef;--ink-2:#9c9c9c;--grid:#303030;--axis:#474747;
--series-1:#338ced;--series-2:#e76624;--series-3:#00a888}}
.bg{fill:var(--surface)} .title{fill:var(--ink);font-size:14px;font-weight:600} .note{fill:var(--ink-2);font-size:12px}
.label{fill:var(--ink);font-size:12px} .tick{fill:var(--ink-2);font-size:11px;font-variant-numeric:tabular-nums}
.grid{stroke:var(--grid);stroke-width:1} .zero{stroke:var(--axis);stroke-width:1.5}
</style>"""


def ticks(low: float, high: float, count: int = 5) -> list[float]:
    """Round tick values that cover [low, high]."""
    if high <= low:
        high = low + 1
    raw = (high - low) / count
    step = 10 ** math.floor(math.log10(raw))
    step *= next(m for m in (1, 2, 2.5, 5, 10) if step * m >= raw)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    return [round(k * step, 6) for k in range(first, last + 1)]


def interval_chart(title: str, note: str, labels: Sequence[str],
                   series: Sequence[tuple[str, Mapping[str, tuple[float, float | None]]]],
                   axis_label: str, zero: bool = False, width: int = 680) -> str:
    """One row per label; per series a dot at the mean and, when given, a line over its 95% interval.

    ``series``: (name, {label: (mean, half width or None)}). The axis starts at 0 unless values are below it."""
    left, right, top, row = 120, 24, 74 if len(series) > 1 else 56, 30
    bottom = top + row * len(labels)
    height = bottom + 46
    ends = [v for _, data in series for mean, half in data.values() for v in (mean - (half or 0), mean + (half or 0))]
    scale = ticks(min(ends + [0]), max(ends + [0]))
    low, high = scale[0], scale[-1]

    def x(value: float) -> float:
        return left + (value - low) / (high - low) * (width - left - right)

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
           f'role="img" aria-label="{html.escape(title)}">', STYLE, f'<rect class="bg" width="{width}" height="{height}"/>',
           f'<text class="title" x="12" y="22">{html.escape(title)}</text>',
           f'<text class="note" x="12" y="40">{html.escape(note)}</text>']
    if len(series) > 1:                                 # a legend for two or more series
        position = left
        for (name, _), var in zip(series, SERIES):
            out.append(f'<circle cx="{position + 5}" cy="56" r="5" fill="var({var})"/>'
                       f'<text class="note" x="{position + 15}" y="60">{html.escape(name)}</text>')
            position += 40 + 8 * len(name)
    for value in scale:
        out.append(f'<line class="grid" x1="{x(value):.1f}" y1="{top - 6}" x2="{x(value):.1f}" y2="{bottom}"/>'
                   f'<text class="tick" x="{x(value):.1f}" y="{bottom + 16}" text-anchor="middle">{value:g}</text>')
    if zero:
        out.append(f'<line class="zero" x1="{x(0):.1f}" y1="{top - 6}" x2="{x(0):.1f}" y2="{bottom}"/>')
    out.append(f'<text class="note" x="{(left + width - right) / 2:.0f}" y="{bottom + 36}" text-anchor="middle">'
               f'{html.escape(axis_label)}</text>')
    offsets = [0.0] if len(series) == 1 else [-5 + 10 * k / (len(series) - 1) for k in range(len(series))]
    for i, label in enumerate(labels):
        y = top + row * i + row / 2
        out.append(f'<text class="label" x="{left - 10}" y="{y + 4:.1f}" text-anchor="end">{html.escape(label)}</text>')
        for (name, data), var, offset in zip(series, SERIES, offsets):
            if label not in data:
                continue
            mean, half = data[label]
            if half:
                out.append(f'<line x1="{x(mean - half):.1f}" y1="{y + offset:.1f}" x2="{x(mean + half):.1f}" y2="{y + offset:.1f}" '
                           f'stroke="var({var})" stroke-width="2" stroke-linecap="round"/>')
            tip = f"{label}, {name}: {mean:.1f} s" + (f" (95%: {mean - half:.1f} to {mean + half:.1f})" if half else "")
            out.append(f'<circle cx="{x(mean):.1f}" cy="{y + offset:.1f}" r="4.5" fill="var({var})" stroke="var(--surface)" '
                       f'stroke-width="2"><title>{html.escape(tip)}</title></circle>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def charts(scenario: str, part: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    """File name -> SVG for one scenario: delay per controller, and the subject minus each other controller."""
    models = list(part)
    first = part[models[0]]
    labels = [row["controller"] for row in first["rows"]]
    seeds = len(first["seeds"])
    result = {f"{scenario}-delay.svg": interval_chart(
        f"{scenario}: average delay per vehicle",
        f"Mean over {seeds} seeds; seeds differ a lot in traffic, so compare controllers in the paired chart",
        labels, [(model, {row["controller"]: (row["mean_delay_s"], None) for row in part[model]["rows"]}) for model in models],
        "Average delay per vehicle (s)")}
    others = [name for name in labels if name in first["subject_vs"]]
    if others:
        result[f"{scenario}-paired.svg"] = interval_chart(
            f"{scenario}: {SUBJECT} minus each other controller",
            f"Paired by seed (same cars), mean with 95% interval over {seeds} seeds; left of 0 = {SUBJECT} better",
            others, [(model, {name: (d["mean_s"], d["interval_s"]) for name, d in part[model]["subject_vs"].items()})
                     for model in models], "Difference in average delay (s)", zero=True)
    return result


# ---------------------------------------------------------------- Markdown
def _difference(d: Mapping[str, Any]) -> str:
    width = "" if d["interval_s"] is None else f" ± {d['interval_s']:.1f}"
    return f"{d['mean_s']:+.1f} s{width}"


def _row_cells(row: Mapping[str, Any]) -> list[str]:
    return [f"{row['mean_stops']:.2f}", f"{row['longest_wait_s']:.0f} s", f"{row['long_waits_percent']:.1f}%",
            f"{row['finished_percent']:.1f}%", str(row["spillbacks_between_junctions"]),
            f"{row['green_into_full_road_per_hour_s']:.0f} s", f"{row['blocked_between_junctions_per_hour_s']:.0f} s",
            str(row["longest_chain_roads"]), str(row["controller_fallbacks"]), str(row["collisions"]), str(row["teleports"])]


def _table(header: Sequence[str], rows: Sequence[Sequence[str]], right_from: int = 1) -> list[str]:
    lines = ["| " + " | ".join(header) + " |",
             "| " + " | ".join("---" if i < right_from else "---:" for i in range(len(header))) + " |"]
    return lines + ["| " + " | ".join(row) + " |" for row in rows]


def forecast_lines(report: Mapping[str, Any]) -> list[str]:
    """The forecast's final test (``traffic_forecasting.final_test`` report.json): errors in vehicles, 60 s ahead."""
    def cells(name: str, scores: Mapping[str, Any], key: str) -> list[str]:
        s = scores["groups"][key]["horizons_s"]["60"]
        return [name, f"{s['mean_arrivals']:.2f}", f"{s['mae']['model']:.2f}", f"{s['mae']['average_5min']:.2f}",
                f"{s['mae']['last_period']:.2f}", f"{s['inside_range_percent']:.0f}%"]
    groups = report["scores"]["groups"]
    rows = [cells(f"{key.split(':', 1)[1]}", report["scores"], key) for key in groups if key.startswith("scenario:")]
    rows.append(cells("all trained scenarios", report["scores"], "all"))
    rows += [cells(f"{name} (not trained on)", scores, "all") for name, scores in report.get("not_trained_on", {}).items()]
    return [f"Model `{report['model_version']}`, trained on {', '.join(report['trained_on_scenarios'])} (training seeds only), "
            f"scored once on the test seeds with fixed signals and random greens. Error in vehicles arriving within 60 s "
            f"(mean absolute error), next to the two simple forecasts:", "",
            *_table(["Scenario", "Arrivals", "Model", "5-min average", "Last minute", "Inside 80% range"], rows),
            "", f"Teleports: {report['teleports']}, vehicles in collisions: {report['colliding_vehicles']}.", ""]


def markdown(header: Mapping[str, Any], analysis: Mapping[str, Mapping[str, Mapping[str, Any]]],
             chart_files: Mapping[str, Sequence[str]], forecast: Mapping[str, Any] | None = None) -> str:
    final = header["final"]
    seeds = header["seeds"]
    length = "each scenario for its own duration" if header["duration_s"] is None else f"{header['duration_s']:g} s per run"
    lines = [f"# Experiment comparison{'' if final else ' (development run, not the final result)'}", "",
             f"Generated by `python -m traffic_simulation.experiment` (decision 0026) from commit `{header['commit']}`. "
             f"{len(seeds)} {'test' if final else 'development'} seeds ({seeds[0]}-{seeds[-1]}), {length}; "
             f"every controller gets exactly the same vehicles "
             f"on each seed. Delay is the time a vehicle lost against driving freely plus the time it waited to enter, "
             f"counting vehicles still on their way at the end. Driving models: {', '.join(header['car_following'])}. "
             f"Simulator: {header.get('sumo_version', 'unknown')}.", ""]
    # Headline
    cases = not_winning(analysis)
    any_subject = any(part["subject_vs"] for models in analysis.values() for part in models.values())
    if any_subject:
        lines += ["## Headline", "",
                  f"`{SUBJECT}` minus each other controller, paired by seed: mean difference in average delay with its 95% "
                  f"interval, and on how many seeds `{SUBJECT}` was better. \"better\" means the whole interval is below 0.", ""]
        others = [name for name in next(iter(next(iter(analysis.values())).values()))["rank"] if name != SUBJECT]
        rows = []
        for scenario, models in analysis.items():
            for model, part in models.items():
                rows.append([f"`{scenario}`", model, f"{part['rank'].get(SUBJECT)} of {len(part['rank'])}"] + [
                    f"{_difference(part['subject_vs'][name])} ({part['subject_vs'][name]['verdict']}, "
                    f"{part['subject_vs'][name]['better_on_seeds']}/{part['subject_vs'][name]['seeds']})"
                    if name in part["subject_vs"] else "" for name in others])
        lines += _table(["Scenario", "Driving model", f"`{SUBJECT}` rank", *[f"vs `{name}`" for name in others]], rows, 2) + [""]
        lines += [f"### Where `{SUBJECT}` does not clearly win", ""]
        lines += [f"- `{c['scenario']}`, {c['car_following']}: against `{c['controller']}` {_difference(c)} "
                  f"({c['verdict']}; better on {c['better_on_seeds']} of {c['seeds']} seeds)" for c in cases] or ["- None."]
        lines += [""]
    # Ranking under the driving models (change 11)
    changes = rank_changes(analysis)
    if changes:
        lines += ["## Ranking under both driving models (change 11)", "",
                  "Every controller was tuned, and the forecast and queueing models fitted, under Krauss; nothing was retuned "
                  "for IDM. So this shows whether the results hold under another driving model, not what retuning would give.", ""]
        for scenario, moved in changes.items():
            orders = "; ".join(f"{model}: " + ", ".join(row["controller"] for row in part["rows"])
                               for model, part in analysis[scenario].items())
            lines.append(f"- `{scenario}`: {orders}. " + (
                "Same order under every model." if not moved else "Changed: " + ", ".join(
                    f"`{m['controller']}` " + " -> ".join(str(r) for r in m["ranks"].values()) for m in moved) + "."))
        lines += [""]
    # Per scenario
    for scenario, models in analysis.items():
        lines += [f"## `{scenario}`", ""]
        lines += [f"![{scenario}: {'average delay' if name.endswith('-delay.svg') else f'{SUBJECT} minus each other controller'}]"
                  f"(charts/{name})" for name in chart_files[scenario]] + [""]
        for model, part in models.items():
            rows = [[f"`{row['controller']}`", str(part["rank"][row["controller"]]),
                     f"{row['mean_delay_s']:.1f} s" + ("" if row["mean_delay_interval_s"] is None else f" ± {row['mean_delay_interval_s']:.1f}"),
                     _difference(part["subject_vs"][row["controller"]]) if row["controller"] in part["subject_vs"] else "",
                     part["subject_vs"][row["controller"]]["verdict"] if row["controller"] in part["subject_vs"] else "",
                     f"{part['subject_vs'][row['controller']]['better_on_seeds']}/{part['subject_vs'][row['controller']]['seeds']}"
                     if row["controller"] in part["subject_vs"] else ""] for row in part["rows"]]
            lines += [f"### `{scenario}`, {model}", "",
                      *_table(["Controller", "Rank", "Delay (95%)", f"`{SUBJECT}` minus it", "Verdict", f"`{SUBJECT}` better on"], rows, 1), "",
                      *_table(["Controller", "Stops", "Longest wait", "Over 5 min", "Finished", "Spillbacks", "Full-road green",
                               "Blocked", "Chain", "Fallbacks", "Collisions", "Teleports"],
                              [[f"`{row['controller']}`", *_row_cells(row)] for row in part["rows"]], 1), ""]
            if part["subject_decision_ms"]:
                d = part["subject_decision_ms"]
                text = (f"`{SUBJECT}` decision time, median of its {d['runs']} runs: {d['median_mean']:,.0f} ms on average, "
                        f"{d['median_p99']:,.0f} ms at the 99th percentile")
                if d["longest_unpaused"] is not None:
                    text += f"; longest decision {d['longest_unpaused']:,.0f} ms"
                text += ". Measured while other runs shared the machine, so longer than in a run on its own."
                if d["paused_runs"]:
                    text += (f" {d['paused_runs']} of the runs include a pause of over {PAUSE_MS // 1000} s (the computer "
                             f"slept), which is not time spent deciding; their averages are left in, so the median is used.")
                lines += [text, ""]
    if forecast is not None:
        lines += ["## Forecast: final test", "", *forecast_lines(forecast)]
    comparisons = sum(len(part["subject_vs"]) for models in analysis.values() for part in models.values())
    lines += ["## How to read this", "",
              f"- Each controller's own interval mostly shows how much the seeds differ in traffic; the paired differences "
              f"decide. There are {comparisons} paired comparisons with 95% intervals, so one or two may mislead by chance.",
              "- Spillbacks count events on roads between junctions; full-road green and blocked time are lane-seconds per "
              "hour; chain is the longest run of roads that filled up one after the other (decisions 0013, 0022, 0025).",
              "- `actuated` is SUMO's own program and decides every second; the other controllers decide every 5 s.",
              "- Detectors work perfectly: sensor faults (change 7) were left out. Controllers see only sensor data; "
              "ground truth is used only to measure.",
              "- Settings were tuned on the tuning seeds only; the test seeds were simulated once, for this report."
              if final else "- Development seeds only: these numbers may not be quoted as results.", ""]
    return "\n".join(lines)

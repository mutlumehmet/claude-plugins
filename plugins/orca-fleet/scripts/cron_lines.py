#!/usr/bin/env python3
"""The crons a fleet role keeps, built from the project's .claude/orca-strator.json.

Usage:
  cron_lines.py orchestrator [--fleet <id>] [--root <project dir>] [--json]
  cron_lines.py admiral [--root <project dir>] [--json]

Prints one line per cron, `<name>\t<five-field cron>\t<prompt>`, for the session to create
with CronCreate (recurring). conduct (Start, wake), the hand-over template and orca-move's
after-move all build the crons from this, so they agree.

A schedule value may be a full five-field cron ("27 */2 * * *") or, as before, only the minute
field ("13,43", read as "13,43 * * * *"). `crons.nudge` is optional: absent or null means no
nudge cron, because the status round ends with the nudge round. A fleet entry under `fleets`
lays its `crons` over the top-level ones key by key (a fleet may set "nudge": null to drop an
inherited one). Defaults: status "13,43"; admiral rollup "28".
"""
import argparse
import json
import re
import sys
from pathlib import Path

DEFAULT_STATUS = "13,43"
DEFAULT_ROLLUP = "28"
FIELD = re.compile(r"^[0-9*/,\-]+$")


def schedule(value):
    """A config value as a five-field cron, or None for absent/null/empty. Raises ValueError."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    parts = s.split()
    if len(parts) == 1:
        parts = [parts[0], "*", "*", "*", "*"]
    if len(parts) != 5 or not all(FIELD.match(p) for p in parts):
        raise ValueError(f"not a cron or a minute field: {value!r}")
    return " ".join(parts)


def find_root(start):
    p = Path(start).resolve()
    for d in [p, *p.parents]:
        if (d / ".claude" / "orca-strator.json").is_file():
            return d
    return None


def load(root):
    return json.loads((Path(root) / ".claude" / "orca-strator.json").read_text())


def orchestrator_crons(cfg, fleet=None):
    crons = dict(cfg.get("crons") or {})
    fleets = cfg.get("fleets") or {}
    if fleet:
        if fleet not in fleets:
            raise KeyError(f"no fleet {fleet!r} in fleets")
        crons.update((fleets[fleet] or {}).get("crons") or {})
    suffix = f" --fleet {fleet}" if fleet and fleets else ""
    out = [("status", schedule(crons.get("status", DEFAULT_STATUS)) or schedule(DEFAULT_STATUS),
            f"/orca-fleet:conduct status{suffix}")]
    nudge = schedule(crons.get("nudge"))
    if nudge:
        out.append(("nudge", nudge, f"/orca-fleet:conduct nudge{suffix}"))
    return out


def admiral_crons(cfg):
    a = (cfg.get("admiral") or {}).get("crons") or {}
    return [("rollup", schedule(a.get("rollup", DEFAULT_ROLLUP)) or schedule(DEFAULT_ROLLUP),
             "/orca-fleet:admiral rollup")]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("role", choices=["orchestrator", "admiral"])
    ap.add_argument("--fleet")
    ap.add_argument("--root")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.root) if a.root else find_root(Path.cwd())
    if not root or not (root / ".claude" / "orca-strator.json").is_file():
        print("no .claude/orca-strator.json found", file=sys.stderr)
        return 2
    try:
        cfg = load(root)
        rows = orchestrator_crons(cfg, a.fleet) if a.role == "orchestrator" else admiral_crons(cfg)
    except (ValueError, KeyError, json.JSONDecodeError) as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps([{"name": n, "cron": c, "prompt": p} for n, c, p in rows]))
    else:
        for n, c, p in rows:
            print(f"{n}\t{c}\t{p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

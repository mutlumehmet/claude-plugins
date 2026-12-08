#!/usr/bin/env python3
"""Before a one-way action on a record, list the planned sessions that use it.

Usage: fixtures_check.py --record <id> --action "<what you are about to do>" [--project <dir>]

Reads `fixtures` in .claude/orca-strator.json: each session maps to its records (ids with a note) and
optional `ready` and `oneWay` lists. `oneWay` names the project's actions that cannot be put back
from the app's own screens (for example "freeze", "publish", "status past sign-off"); real email and
delete always count. The record matches a session when one of its records starts with the id (or
the id starts with it, for short ids). The action matches when it contains a oneWay item's first
word (case ignored), or "email" or "delete".

Exit 0: no planned session uses the record, or the action is not one-way.
Exit 1: one or more sessions use it and the action is one-way: printed, one per line, with the
        record's note. Do not act: use another record, copy it first, or ask your reporter.
Exit 2: usage problem or no config.
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ALWAYS = ("email", "delete")


def find_config(start):
    p = Path(start).resolve()
    for d in (p, *p.parents):
        c = d / ".claude" / "orca-strator.json"
        if c.is_file():
            return c
    return None


def sessions(fixtures):
    """(name, records, oneWay) for every session; a plain list means records only."""
    for name, val in (fixtures or {}).items():
        if isinstance(val, list):
            yield name, val, []
        elif isinstance(val, dict):
            yield name, list(val.get("records") or []), list(val.get("oneWay") or [])


def one_way(action, items):
    a = action.lower()
    words = [w.split()[0].lower() for w in items if isinstance(w, str) and w.split()] + list(ALWAYS)
    return [w for w in words if re.search(rf"\b{re.escape(w)}", a)]


def check(fixtures, record, action):
    rid = record.lower()
    hits = []
    for name, records, ow in sessions(fixtures):
        for r in records:
            head = str(r).split()[0].lower() if str(r).split() else ""
            if head and (head.startswith(rid) or rid.startswith(head)):
                why = one_way(action, ow)
                if why:
                    hits.append((name, str(r), why[0]))
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check a one-way action against planned sessions' fixtures.")
    ap.add_argument("--record", required=True)
    ap.add_argument("--action", required=True)
    ap.add_argument("--project", default=".")
    a = ap.parse_args(argv)
    cfg = find_config(a.project)
    if not cfg:
        print("No .claude/orca-strator.json found.", file=sys.stderr)
        return 2
    try:
        fixtures = json.loads(cfg.read_text()).get("fixtures") or {}
    except (OSError, ValueError) as e:
        print(f"Cannot read {cfg}: {e}", file=sys.stderr)
        return 2
    hits = check(fixtures, a.record, a.action)
    if not hits:
        print(f"OK: no planned session uses {a.record} for a one-way action like this.")
        return 0
    for name, rec, word in hits:
        print(f"STOP: session '{name}' uses {rec}; '{word}' is one-way there. Use another record, copy it first, or ask.")
    return 1


if __name__ == "__main__":
    sys.exit(main())

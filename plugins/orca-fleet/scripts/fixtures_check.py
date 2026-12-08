#!/usr/bin/env python3
"""Before a one-way action on a record, list the planned sessions that use it.

Usage: fixtures_check.py --record <id> --action "<what you are about to do>" [--project <dir>]

Reads `fixtures` in .claude/orca-strator.json: each session maps to its records (ids with a note) and
optional `ready` and `oneWay` lists (records may also be grouped by type in a map). `oneWay` names the
project's actions that cannot be put back from the app's own screens (for example "freeze/frozen",
"publish", "status past sign-off/signed off"); sending (email, mail, send, sent) and deleting
(delete, remove, drop) always count, stemmed the same way. The record matches a session when one of its records starts with the id
(or the id starts with it, at least 4 characters). The action matches when it contains the stem of
a oneWay item's first word or of any "/" alternative (case ignored): "freeze" matches "freezing",
"publish" matches "published"; list irregular forms and status names as alternatives. A plain-list
session is checked for sending and deleting only.

Exit 0: no planned session uses the record, or the action is not one-way.
Exit 1: one or more sessions use it and the action is one-way: printed, one per line, with the
        record's note. Do not act: use another record, copy it first, or ask your reporter.
Exit 2: usage problem, a record id under 4 characters, no config or a malformed one.
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ALWAYS = ("email", "e-mail", "mail", "send", "sent", "delete", "remove", "drop")  # stemmed like oneWay items


class ConfigError(ValueError):
    pass


def find_config(start):
    p = Path(start).resolve()
    for d in (p, *p.parents):
        c = d / ".claude" / "orca-strator.json"
        if c.is_file():
            return c
    return None


def _records(val):
    """Records as a flat list of strings: a list, or a dict of lists (records grouped by type)."""
    if isinstance(val, list):
        out = []
        for r in val:
            if isinstance(r, (str, int)):
                out.append(str(r))
            elif isinstance(r, dict) and r.get("id"):
                out.append(f'{r["id"]} {r.get("note", "")}'.strip())
            else:
                raise ConfigError(f"a record must be an id string or an object with id, not {r!r}")
        return out
    if isinstance(val, dict):
        out = []
        for v in val.values():
            out += _records(v) if isinstance(v, (list, dict)) else ([str(v)] if isinstance(v, (str, int)) else [])
        return out
    if isinstance(val, str):
        return [val]
    raise ConfigError(f"records must be a list or a map of lists, not {type(val).__name__}")


def sessions(fixtures):
    """(name, records, oneWay) for every session; a plain list means records only (then only the
    always-one-way actions, email and delete, are checked)."""
    if not isinstance(fixtures, dict):
        raise ConfigError("fixtures must be a map from session to records")
    for name, val in fixtures.items():
        if isinstance(val, dict):
            ow = val.get("oneWay") or []
            if not isinstance(ow, list):
                raise ConfigError(f"fixtures.{name}.oneWay must be a list")
            yield name, _records(val.get("records") or []), [w for w in ow if isinstance(w, str)]
        else:
            yield name, _records(val), []


def _stems(item):
    """Match forms of an item: each "/" alternative's first word, cut to its stem (all but the last
    letter, at least 4), so "freeze" also matches "freezing" and "publish" matches "published".
    Irregular forms are listed as alternatives: "freeze/frozen"."""
    out = []
    for alt in item.split("/"):
        w = alt.split()
        if w:
            word = w[0].lower()
            out.append(word[:max(4, len(word) - 1)])
    return out


def one_way(action, items):
    a = action.lower()
    stems = [st for it in list(items) + list(ALWAYS) for st in _stems(it)]
    return [st for st in stems if re.search(rf"\b{re.escape(st)}", a)]


def check(fixtures, record, action):
    rid = record.strip().lower()
    if len(rid) < 4:
        raise ConfigError("give at least 4 characters of the record id")
    hits = []
    for name, records, ow in sessions(fixtures):
        for r in records:
            head = r.split()[0].lower() if r.split() else ""
            if len(head) >= 4 and (head.startswith(rid) or rid.startswith(head)):
                why = one_way(action, ow)
                if why:
                    hits.append((name, r, why[0]))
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
        data = json.loads(cfg.read_text())
        if not isinstance(data, dict):
            raise ConfigError("the config is not a JSON object")
        hits = check(data.get("fixtures") or {}, a.record, a.action)
    except (OSError, ValueError) as e:
        print(f"Cannot check with {cfg}: {e}", file=sys.stderr)
        return 2
    if not hits:
        print(f"OK: no planned session uses {a.record} for a one-way action like this.")
        return 0
    for name, rec, word in hits:
        print(f"STOP: session '{name}' uses {rec}; '{word}' is one-way there. Use another record, copy it first, or ask.")
    return 1


if __name__ == "__main__":
    sys.exit(main())

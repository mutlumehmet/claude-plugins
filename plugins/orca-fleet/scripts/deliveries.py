#!/usr/bin/env python3
"""Delivery check: has every promised channel really been sent before an item is called told?

An item (a ticket, a request) is often answered on several channels: a reply in the ticket thread,
a chat message, an email. Marking it "replied" or "closed" after one of them went, while another was
held or forgotten, tells the person something false. This script reads the project's tracker and
lists every item at or past the "told" stage with a required channel that is not marked as sent.

Config, in `.claude/orca-strator.json`:

    "deliveries": {
      "tracker": "notes/issues.md",          # markdown file with one table row per item
      "section": "Issues",                   # optional: only read the table under this heading
      "toldStage": "7 Replied",              # stage from which the person counts the item as told
      "ticket": ["ticket thread", "chat", "email"],   # <kind>: the channels each item needs
      "idPattern": {"ticket": "^T\\\\d+$"},  # optional; needed only when there are several kinds
      "stagePattern": "\\\\bStage (\\\\d+) [A-Z]"   # optional; group 1 is the stage number
    }

Every key whose value is a list is a kind. An item is a table row whose first cell matches the
kind's id pattern (default: letters, optional dash, digits, e.g. P12 or T-3). Its stage is the last
stage mention in the row (rows are appended to over time). With a numbered toldStage, an item is
"at or past" it when that number is the same or higher; with a word-only toldStage, when the row
mentions it.

Each channel is marked in the row, the latest marker for a channel wins:

    <channel>: Sent <YYYY-MM-DD HH:MM> <proof>       proof = message id, link or reply id
    <channel>: Not needed: <the person's words>
    <channel>: Held <YYYY-MM-DD HH:MM> <the person's words, when, what it was pressed on>

Anything else (no marker, a Sent without a time or proof) counts as missing. Held counts as not
delivered and is also counted in the "Held sends" line.

Usage:
    deliveries.py check [--project DIR] [--item ID ...] [--json] [--now ISO]

`--item` checks just those items whatever their stage: run it before moving an item to the told
stage or closing it. Exit 0: everything at or past the told stage is delivered. Exit 1: at least one
channel is missing or held. Exit 2: no or broken config, or tracker missing.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

sys.dont_write_bytecode = True

RESERVED = {"tracker", "section", "toldStage", "idPattern", "stagePattern"}
DEFAULT_ID = r"^[A-Za-z]{1,4}-?\d+[a-z]?$"
DEFAULT_STAGE = r"\bStage (\d+) [A-Z]"
TIME = r"(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?(?:Z|\s?UTC)?)"


class ConfigError(Exception):
    pass


def load_config(project):
    path = os.path.join(project, ".claude", "orca-strator.json")
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        raise ConfigError(f"no config at {path}")
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} is not valid JSON: {e}")
    d = cfg.get("deliveries")
    if not isinstance(d, dict):
        raise ConfigError(f"no `deliveries` key in {path}")
    return parse_config(d)


def parse_config(d):
    for key in ("tracker", "toldStage"):
        if not isinstance(d.get(key), str) or not d[key].strip():
            raise ConfigError(f"deliveries.{key} must be a non-empty string")
    kinds = {k: v for k, v in d.items() if k not in RESERVED and isinstance(v, list)}
    if not kinds:
        raise ConfigError('deliveries needs at least one kind, e.g. "ticket": ["chat", "email"]')
    for k, chans in kinds.items():
        if not chans or not all(isinstance(c, str) and c.strip() for c in chans):
            raise ConfigError(f"deliveries.{k} must be a list of channel names")
    ids = d.get("idPattern") or {}
    if isinstance(ids, str):
        ids = {k: ids for k in kinds}
    if len(kinds) > 1 and any(k not in ids for k in kinds):
        raise ConfigError("with several kinds, deliveries.idPattern needs a pattern for each kind")
    try:
        id_res = {k: re.compile(ids.get(k, DEFAULT_ID)) for k in kinds}
        stage_re = re.compile(d.get("stagePattern") or DEFAULT_STAGE)
    except re.error as e:
        raise ConfigError(f"bad pattern in deliveries: {e}")
    told = d["toldStage"].strip()
    m = re.match(r"(\d+)", told)
    return {
        "tracker": d["tracker"],
        "section": d.get("section"),
        "told": told,
        "toldNumber": int(m.group(1)) if m else None,
        "kinds": kinds,
        "idRes": id_res,
        "stageRe": stage_re,
    }


def section_lines(text, section):
    lines = text.splitlines()
    if not section:
        return lines
    want = section.strip().lstrip("#").strip().lower()
    out, inside, level = [], False, 0
    for line in lines:
        h = re.match(r"^(#+)\s+(.*?)\s*$", line)
        if h:
            if inside and len(h.group(1)) <= level:
                break
            if not inside and h.group(2).strip().lower() == want:
                inside, level = True, len(h.group(1))
                continue
        if inside:
            out.append(line)
    if not inside:
        raise ConfigError(f"section '{section}' not found in tracker")
    return out


def rows(lines):
    for line in lines:
        s = line.strip()
        if not s.startswith("|") or re.match(r"^\|[\s:|-]+\|?$", s):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if cells:
            yield cells[0], s


def stage_of(row, cfg):
    found = list(cfg["stageRe"].finditer(row))
    if not found:
        return None
    m = found[-1]
    try:
        return int(m.group(1))
    except (IndexError, ValueError):
        return m.group(0)


def at_or_past(row, stage, cfg):
    if cfg["toldNumber"] is not None:
        return isinstance(stage, int) and stage >= cfg["toldNumber"]
    return cfg["told"].lower() in row.lower()


def parse_time(s):
    s = s.replace("UTC", "").replace("Z", "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


def channel_state(row, channel):
    """Return (state, detail, time) for the latest marker of this channel in the row."""
    pat = re.compile(
        r"(?i)(?<![\w-])" + re.escape(channel) + r"\s*:\s*(sent|not needed|held)\b\s*:?\s*([^;|]*)"
    )
    found = list(pat.finditer(row))
    if not found:
        return "missing", "no marker", None
    m = found[-1]
    word, rest = m.group(1).lower(), m.group(2).strip()
    if word == "not needed":
        if not rest:
            return "missing", "Not needed without the person's words", None
        return "not needed", rest, None
    t = re.match(TIME + r"\s*(.*)$", rest)
    if not t:
        return "missing", f"{word.capitalize()} without a YYYY-MM-DD HH:MM time", None
    when, tail = t.group(1), t.group(2).strip()
    if not tail:
        what = "proof" if word == "sent" else "the person's words"
        return "missing", f"{word.capitalize()} without {what}", None
    return ("sent" if word == "sent" else "held"), f"{when} {tail}", parse_time(when)


def kind_of(item_id, cfg):
    for k, rx in cfg["idRes"].items():
        if rx.search(item_id):
            return k
    return None


def check(text, cfg, items=None):
    wanted = {i.lower() for i in items} if items else None
    seen, results = set(), []
    for first, row in rows(section_lines(text, cfg["section"])):
        kind = kind_of(first, cfg)
        if not kind or first.lower() in seen:
            continue
        if wanted is not None and first.lower() not in wanted:
            continue
        stage = stage_of(row, cfg)
        if wanted is None and not at_or_past(row, stage, cfg):
            continue
        seen.add(first.lower())
        chans = []
        for c in cfg["kinds"][kind]:
            state, detail, when = channel_state(row, c)
            chans.append({"channel": c, "state": state, "detail": detail,
                          "time": when.isoformat() if when else None})
        results.append({"id": first, "kind": kind, "stage": stage, "channels": chans,
                        "delivered": all(c["state"] in ("sent", "not needed") for c in chans)})
    if wanted is not None:
        for i in items:
            if i.lower() not in seen:
                results.append({"id": i, "kind": None, "stage": None, "channels": [],
                                "delivered": False, "error": "not found in tracker"})
    return results


def held_summary(results, cfg, now):
    order = []
    for chans in cfg["kinds"].values():
        for c in chans:
            if c not in order:
                order.append(c)
    counts = {c: 0 for c in order}
    oldest = None
    for r in results:
        for c in r["channels"]:
            if c["state"] == "held":
                counts[c["channel"]] += 1
                t = datetime.fromisoformat(c["time"]) if c["time"] else None
                if t and (oldest is None or t < oldest[0]):
                    oldest = (t, r["id"], c["channel"])
    if not any(counts.values()):
        return "Held sends: none", counts
    parts = ", ".join(f"{c} {n}" for c, n in counts.items())
    if oldest:
        parts += f"; oldest {age(now - oldest[0])} ({oldest[1]} {oldest[2]})"
    return f"Held sends: {parts}", counts


def age(delta):
    s = max(0, int(delta.total_seconds()))
    if s >= 86400:
        return f"{s // 86400}d"
    if s >= 3600:
        return f"{s // 3600}h"
    return f"{s // 60}m"


def label(c):
    return {"sent": "sent", "not needed": "not needed", "held": "HELD", "missing": "MISSING"}[c["state"]]


def report(results, cfg, now, items=None):
    held_line, _ = held_summary(results, cfg, now)
    bad = [r for r in results if not r["delivered"]]
    scope = f"items {', '.join(items)}" if items else f"items at or past '{cfg['told']}'"
    out = [held_line, f"Delivery check: {cfg['tracker']}, {scope}: {len(results)} checked, "
           f"{len(bad)} not delivered."]
    for r in bad:
        if r.get("error"):
            out.append(f"  {r['id']}: {r['error']}")
            continue
        chans = "; ".join(
            f"{c['channel']} {label(c)}" + (f" ({c['detail']})" if c["state"] != "sent" else "")
            for c in r["channels"])
        stage = f" (stage {r['stage']})" if r["stage"] is not None else ""
        out.append(f"  {r['id']}{stage}: {chans}")
    if bad:
        out.append("Do not call these told, replied, sent or closed. Say it per channel, "
                   "e.g. 'chat sent, ticket thread HELD'.")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check every required channel was sent.")
    ap.add_argument("command", choices=["check"])
    ap.add_argument("--project", default=os.getcwd())
    ap.add_argument("--item", nargs="+", help="check just these items, whatever their stage")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now", help="ISO time to measure ages from (tests)")
    a = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    if a.now:
        now = datetime.fromisoformat(a.now.replace("Z", "+00:00"))
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
    try:
        cfg = load_config(a.project)
        path = os.path.join(a.project, cfg["tracker"])
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except FileNotFoundError:
            raise ConfigError(f"tracker {path} not found")
        results = check(text, cfg, a.item)
    except ConfigError as e:
        print(f"deliveries: {e}", file=sys.stderr)
        return 2
    if a.json:
        held_line, counts = held_summary(results, cfg, now)
        print(json.dumps({"held": counts, "heldLine": held_line, "items": results}, indent=1))
    else:
        print(report(results, cfg, now, a.item))
    return 0 if all(r["delivered"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())

"""Add a new Champions regulation from its published roster in one command.

The new entry is a superset of a parent regulation: the parent's rules and
fields, the parent's ``legal_pokemon`` plus every species in the roster file,
and the parent's ``legal_mega_stones`` plus any ``--mega-stone`` given. The
parent's ``end_date`` is closed at the new start (exclusive) when it ends later
or is open. Nothing else in ``regulations.json`` changes, and the file keeps
its hand formatting.

The script prints, but never writes, the ``MEGA_STONE_SPECIES`` /
``MEGA_FORM_ABILITY`` stubs that new stones need in
``src/vgc_mcp_core/calc/mega_evolution.py``, plus a follow-up checklist.

Re-running with the same input changes nothing. ``--dry-run`` prints the diff
and writes nothing. See docs/regulation-updates.md.

Usage::

    python scripts/apply_regulation.py --code reg_md_champs \\
        --name "Champions Regulation MD" \\
        --start 2026-12-02T02:00:00Z --end 2027-03-03T02:00:00Z \\
        --parent reg_mc_champs --legal-list md_roster.txt \\
        [--mega-stone "Example-ite" ...] [--smogon-format FMT] [--dry-run]
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sync_regulations as sync  # noqa: E402
import validate_regulations as validate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REG_PATH = ROOT / "src" / "vgc_mcp_core" / "data" / "regulations.json"
CODE_RE = re.compile(r"^reg_[a-z0-9]+_champs$")


class RegulationError(ValueError):
    """Bad input; the message is shown to the user as-is."""


def parse_instant(value: str, flag: str) -> datetime:
    """ISO date or timestamp -> aware UTC datetime. A bare date is 00:00 UTC."""
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as e:
        raise RegulationError(f"{flag}: {value!r} is not an ISO date/timestamp") from e
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def read_roster(path: Path) -> list[str]:
    """One species per line; blank lines and ``#`` comments are skipped."""
    names = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.append(sync.normalize(line))
    if not names:
        raise RegulationError(f"--legal-list: {path} has no species")
    return names


def _window(reg: dict) -> tuple[datetime | None, datetime | None]:
    return (
        sync.parse_bound(reg.get("start_date"), is_end=False),
        sync.parse_bound(reg.get("end_date"), is_end=True),
    )


def build(
    data: dict,
    code: str,
    name: str,
    start: datetime,
    end: datetime,
    parent_code: str,
    species: list[str],
    stones: list[str],
    smogon_format: str | None = None,
    description: str | None = None,
) -> tuple[dict, list[str], str | None]:
    """Return ``(entry, added_species, new_parent_end)``; ``new_parent_end`` is
    None when the parent's end needs no change. Raises RegulationError."""
    regs = data["regulations"]
    if not CODE_RE.match(code):
        raise RegulationError(f"--code: {code!r} must look like reg_<letters>_champs")
    if parent_code not in regs:
        raise RegulationError(f"--parent: unknown regulation {parent_code!r}")
    parent = regs[parent_code]
    if parent.get("format_system") != "champions":
        raise RegulationError(f"--parent: {parent_code} is not a Champions regulation")
    if end <= start:
        raise RegulationError(f"--end {sync.fmt_instant(end)} must be after --start {sync.fmt_instant(start)}")
    p_start, p_end = _window(parent)
    if p_start is not None and p_start >= start:
        raise RegulationError(
            f"--start {sync.fmt_instant(start)} must be after the parent {parent_code} starts"
        )
    for other, reg in regs.items():
        if other in (code, parent_code) or reg.get("format_system") != "champions":
            continue
        o_start, o_end = _window(reg)
        if o_start is not None and o_start < end and (o_end is None or start < o_end):
            raise RegulationError(
                f"dates overlap {other} ({reg.get('start_date')} to {reg.get('end_date', 'open')})"
            )

    roster, added = sync.merge_roster(parent["legal_pokemon"], set(species))
    mega = list(parent.get("legal_mega_stones", []))
    mega += [s for s in dict.fromkeys(stones) if s not in mega]

    letters = code[len("reg_") : -len("_champs")]
    if smogon_format is None:
        parent_fmt = (parent.get("smogon_formats") or [""])[0]
        smogon_format = re.sub(r"reg[a-z]+$", f"reg{letters}", parent_fmt)
    new_stones = len(mega) - len(parent.get("legal_mega_stones", []))
    entry = {k: v for k, v in parent.items() if k != "provisional"}
    entry.update(
        name=name,
        description=description
        or (
            f"{name} - allowlist format using Stat Points "
            f"({parent.get('sp_per_stat_max')}/stat, {parent.get('sp_total_max')} total). "
            f"Superset of {parent.get('name', parent_code)} plus {len(added)} species"
            + (f" and {new_stones} new Mega Stone(s)." if new_stones else ".")
        ),
        smogon_formats=[smogon_format],
        start_date=sync.fmt_instant(start),
        end_date=sync.fmt_instant(end),
        legal_mega_stones=mega,
        legal_pokemon=roster,
    )
    if "end_date" not in parent:  # keep the parent's key order: end right after start
        keys = list(entry)
        keys.remove("end_date")
        keys.insert(keys.index("start_date") + 1, "end_date")
        entry = {k: entry[k] for k in keys}

    new_parent_end = sync.fmt_instant(start) if p_end is None or p_end > start else None
    if code in regs:
        existing = regs[code]
        # Same input as an earlier run: the description may have been reworded by hand.
        if {k: v for k, v in existing.items() if k != "description"} != {
            k: v for k, v in entry.items() if k != "description"
        }:
            raise RegulationError(f"--code: {code} already exists with different content")
        entry = existing
    return entry, added, new_parent_end


def apply(text: str, **kwargs) -> tuple[str, list[str], list[str]]:
    """Return ``(new_text, added_species, summary)``."""
    data = json.loads(text)
    code, parent_code = kwargs["code"], kwargs["parent_code"]
    existed = code in data["regulations"]
    entry, added, new_parent_end = build(data, **kwargs)
    summary = []
    if new_parent_end:
        text = sync._set_end_date(text, parent_code, new_parent_end)
        data["regulations"][parent_code]["end_date"] = new_parent_end
        summary.append(f"{parent_code} now ends {new_parent_end} (exclusive)")
    if existed:
        summary.append(f"{code} already present and up to date")
    else:
        closing = text.rstrip().rfind("\n  }\n}")
        text = text[:closing] + ",\n" + sync._render_entry(code, entry) + text[closing:]
        data["regulations"][code] = entry
        summary.append(
            f"added {code} ({entry['start_date']} to {entry['end_date']}), superset of "
            f"{parent_code} +{len(added)} species"
            + (f": {', '.join(added)}" if added else "")
        )
    errors: list[str] = []
    validate._try_jsonschema_validate(data, errors)
    validate._validate_invariants(data, errors)
    if json.loads(text) != data:
        errors.append("internal: rendered text does not match the intended data")
    if errors:
        raise RegulationError("result fails validation:\n  " + "\n  ".join(errors))
    return text, added, summary


def mega_stubs(stones: list[str]) -> list[str]:
    """Lines to paste into mega_evolution.py for stones it does not know yet."""
    from vgc_mcp_core.calc.mega_evolution import MEGA_FORM_ABILITY, MEGA_STONE_SPECIES

    stone_lines, ability_lines = [], []
    for stone in dict.fromkeys(stones):
        stem, suffix = (stone[:-2], stone[-2:]) if stone[-2:] in ("-x", "-y", "-z") else (stone, "")
        species = MEGA_STONE_SPECIES.get(stem)
        if species is None:
            stone_lines.append(f'    "{stem}": "<base-species>",  # TODO')
        form = f"{species or '<base-species>'}-mega{suffix}"
        if form not in MEGA_FORM_ABILITY:
            ability_lines.append(f'    "{form}": "<Ability>",  # TODO')
    out = []
    if stone_lines:
        out += ["MEGA_STONE_SPECIES additions:", *stone_lines]
    if ability_lines:
        out += ["MEGA_FORM_ABILITY additions:", *ability_lines]
    return out


CHECKLIST = """\
Follow-up (see docs/regulation-updates.md):
  1. Paste any stubs above into src/vgc_mcp_core/calc/mega_evolution.py and fill the TODOs.
  2. New Mega form names: check PokeAPI has them; new stone/item spellings: check
     data/canonical_names.json and ITEM_ALIASES in utils/normalize.py.
  3. Router: "Reg XX" / "XX" phrasings resolve by pattern; add explicit
     _ALIASES in rules/regulation_router.py only for unusual names.
  4. Docs: CHANGELOG.md, CLAUDE.md / README regulation notes, docs/ mentions of the live reg.
  5. python scripts/validate_regulations.py && python -m pytest tests/champions tests/server -q
  6. Commit, open the PR; Render deploys after CI passes. Then
     python scripts/verify_production.py --expected-sha <sha>"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--code", required=True, help="new reg code, e.g. reg_md_champs")
    ap.add_argument("--name", required=True, help='display name, e.g. "Champions Regulation MD"')
    ap.add_argument("--start", required=True, help="official start, ISO UTC (inclusive)")
    ap.add_argument("--end", required=True, help="official end, ISO UTC (exclusive)")
    ap.add_argument("--parent", required=True, help="reg the new one extends, e.g. reg_mc_champs")
    ap.add_argument("--legal-list", required=True, type=Path, help="roster file, one species per line")
    ap.add_argument("--mega-stone", action="append", default=[], help="new Mega Stone (repeatable)")
    ap.add_argument("--smogon-format", help="default: parent's format with the new letters")
    ap.add_argument("--description", help="default: generated from the parent and the counts")
    ap.add_argument("--dry-run", action="store_true", help="print the diff; change nothing")
    ap.add_argument("--file", type=Path, default=REG_PATH, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    sys.path.insert(0, str(ROOT / "src"))
    try:
        stones = [sync.normalize(s) for s in args.mega_stone]
        text = args.file.read_text(encoding="utf-8")
        new_text, _, summary = apply(
            text,
            code=args.code,
            name=args.name,
            start=parse_instant(args.start, "--start"),
            end=parse_instant(args.end, "--end"),
            parent_code=args.parent,
            species=read_roster(args.legal_list),
            stones=stones,
            smogon_format=args.smogon_format,
            description=args.description,
        )
    except (RegulationError, OSError) as e:
        sys.stderr.write(f"apply_regulation: {e}\n")
        return 2

    print("\n".join(summary))
    if new_text == text:
        print("No change: regulations.json already matches this input.")
    elif args.dry_run:
        sys.stdout.writelines(
            difflib.unified_diff(
                text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                "regulations.json", "regulations.json (proposed)",
            )
        )
        print("\nDry run: nothing written.")
    else:
        args.file.write_text(new_text, encoding="utf-8")
        print(f"Wrote {args.file}")
    stubs = mega_stubs(stones)
    if stubs:
        print("\n" + "\n".join(stubs))
    print("\n" + CHECKLIST)
    return 0


if __name__ == "__main__":
    sys.exit(main())

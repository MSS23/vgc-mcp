# Regulation updates

The server picks the default regulation from the `start_date` / `end_date`
windows in `src/vgc_mcp_core/data/regulations.json`, so a new regulation is a
data change. Two scripts write that file:

- `scripts/apply_regulation.py` adds a Champions regulation from its
  **official** roster. Use it when the announcement is out.
- `scripts/sync_regulations.py` runs from a manually started workflow. It adds a *provisional*
  entry when Smogon lists a format the file does not know yet. It never moves
  an official end date earlier: an open-ended previous reg ends exactly at the
  new start, and a previous reg with a later end keeps it (the provisional reg
  starts at that instant). The provisional reg itself has no `end_date` until
  you fill in the official one.

## Adding a new regulation

1. Save the official roster as a text file, one species per line. Showdown
   spellings are fine (`Mr. Mime`, `Indeedee-F`, `Farfetch’d`). Blank lines
   and `#` comments are skipped. Forms are covered by their base species.

2. Preview the change. This writes nothing:

   ```bash
   python scripts/apply_regulation.py \
     --code reg_md_champs --name "Champions Regulation MD" \
     --start 2026-12-02T02:00:00Z --end 2027-03-03T02:00:00Z \
     --parent reg_mc_champs --legal-list md_roster.txt \
     --mega-stone "Example-ite" --dry-run
   ```

   - `--start` is inclusive and `--end` is exclusive, both ISO UTC.
   - `--parent` is the regulation the new one extends. The new entry copies
     the parent's fields, then adds the roster's new species to the parent's
     `legal_pokemon` and each `--mega-stone` (repeatable) to its
     `legal_mega_stones`. It is always a superset of the parent.
   - If the parent ends after `--start`, or has no end, its `end_date` is set
     to `--start`.
   - `--smogon-format` defaults to the parent's format with the new letters
     (`gen9championsvgc2026regmc` becomes `...regmd`). Pass it when the
     season year changes. `--description` overrides the generated text.

3. Run the same command without `--dry-run` to write the file. Running it
   again with the same input changes nothing. The script exits with code 2
   and a clear message, and writes nothing, when:
   - the parent is unknown or not a Champions regulation;
   - `--end` is not after `--start`, or `--start` is not after the parent's start;
   - the dates overlap another Champions regulation;
   - the code already exists with different content.

   The result is checked with the same schema and invariant checks as
   `scripts/validate_regulations.py`.

## Follow-up steps

The script prints these as a checklist after each run.

1. **Mega stubs.** For each stone that `src/vgc_mcp_core/calc/mega_evolution.py`
   does not know yet, the script prints the `MEGA_STONE_SPECIES` and
   `MEGA_FORM_ABILITY` lines to add. Paste them in and fill the `TODO`s
   (base species, Mega ability). The script never edits that file.
2. **Aliases.** Check that PokeAPI has the new Mega form names. Check that new
   stone and item spellings are in `data/canonical_names.json` or
   `ITEM_ALIASES` (`utils/normalize.py`). "Reg MD" / "MD" phrasings resolve
   by pattern. Add an explicit alias in `rules/regulation_router.py` only for
   unusual names.
3. **Docs.** Add a `CHANGELOG.md` line. Update the regulation notes in
   `CLAUDE.md` (Reg MA/MB/MC section) and the README.
4. **Tests and validation.**

   ```bash
   python scripts/validate_regulations.py
   python -m pytest tests/champions tests/server -q
   ```

5. **Deploy.** Run the [local gate](../AGENTS.md#local-gate), then commit. Render deploys are manual.
   Then check production:

   ```bash
   python scripts/verify_production.py --expected-sha <sha>
   ```

If the sync already added a provisional entry for the same code, the
script stops with "already exists with different content". Delete the
provisional entry first, then run the script.

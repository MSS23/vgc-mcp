# 1.2.0 optimizer audit and release

The optimizer applies nature modifiers to Champions Stat Points. The audit
found and fixed these failures:

| Trigger | Before | After |
| --- | --- | --- |
| Meta spread needs Speed and bulk | Bulk search could spend the Speed budget again | Speed is reserved; final spread stays within 66 SP |
| Meta spread omits nature | Most common tournament nature was used | Four useful natures are compared by verified benchmark coverage, then minimum point cost |
| Full attacker spread or Body Press | Non-attacking investments were discarded; Body Press invested in Attack | Full allocation is preserved, aliases and legacy EV scale remain supported, Body Press invests in Defense |
| Nature change claims savings | An attacking stat or up to two defensive points could be lost | Every accepted suggestion preserves all six stat floors |
| Fully specified survival matchup | Unnecessary remote set lookup could delay the result | No set lookup is needed |

An independent integer-arithmetic test enumerates nature/SP costs and checks
the optimizer's answer. The completed example was also driven through the
real HTTP server and browser card, with exact roll assertions. See the
[verification recipe](../.cursor/skills/verify-vgc-mcp/features/survival.md).

## Validation

- Local gate: **4,924 passed**, 16 live integration tests deselected.
- Ruff clean; mypy ratchet 851 errors against the existing 866 baseline.
  This is a ratchet pass, not a claim that the repository is type-error-free.
- Built and installed `vgc_mcp-1.2.0-py3-none-any.whl`.
- HTTP health, root, stats and MCP calls passed for core (40) and full (212).
- Damage, team and speed cards rendered at desktop and phone widths.
- Independent review by a different model: no blocking findings after fixes.
- Real HTTP/browser evidence: `optimizer-final` verification run, `DOCTOR OK`.

## Product boundaries

Meta target selection is heuristic; it does not exhaust every subset of
opponents. It checks a selected common move, not every move in every set.
Limitless opponent SPs remain labelled assumptions. Nature comparison uses
four useful natures for the inferred offensive role; the dedicated nature
savings tool examines all alternative natures while preserving all stats.
The default 93.75% survival target is not guaranteed survival.

The promo shows the actual local server and card, with animated sprites;
the Claude prompt is an editorial illustration. See the
[video source and credits](../promo/README.md).

## Production handoff

The checked release is pushed to `dev`. Production is a separate manual
step: merge the reviewed release into `main`, deploy `main` in Render,
then run `python scripts/verify_production.py --expected-sha <main-sha>`.
Render auto-deploy is off. These local checks do not claim that the new
version has been deployed or verified against production data.

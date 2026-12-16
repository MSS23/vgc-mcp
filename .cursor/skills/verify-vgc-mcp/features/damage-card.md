# Damage card

In a client that supports MCP Apps, the damage calc opens as an interactive card. The player flips what-if toggles and
changes the matchup without asking again.

## Sub-features

- `card-open`: the card shows the verdict, the range and the HP bar.
- `card-toggle`: Helping Hand changes the range at once, without a server call.
- `card-recalc`: Customize matchup, then Recalculate, calls the tool again and shows the new range.

## How to get to it (user POV)

- Ask for a damage calc in a client with MCP Apps; the assistant calls `render_damage_calc`.

## Driving it with verify.py

Preconditions: the baseline in [README.md](./README.md), and a Python with Playwright and Chromium.

- **Regulation.** `$V call --run $ID set_session_regulation '{"regulation":"Reg F"}' --expect mainline`
- **Phone size.** `$V card --run $ID --width 390` ends with `CARD OK`. The `range` list reads `66-78`, then `96-114`
  with Helping Hand, then `97-115` with the defender at -1 SpD. `recalculated_with` shows the call the card made.
- **Desktop size.** `$V card --run $ID --width 1280`.
- **Proof.** Open `card-390-1-open.png`, `card-390-2-helping-hand.png` and `card-390-3-recalculated-minus-1-spd.png`. The
  numbers match the `range` list, the Helping Hand button looks pressed only in the second, and nothing is cut off.

## Gotchas

- The browser has no network, so sprites show as letters. That is the card's own fallback.
- Moonblast hits one target, so the Spread option in Customize rightly changes nothing.
- The toggles use numbers sent with the first reply. Only Recalculate proves that the card can reach the server.
- The host page is a small stand-in for Claude or ChatGPT. It cannot show a fault in a real client.

# VGC Team Builder - User Guide

Damage calcs, spreads, speed checks and team reviews for Pokemon VGC and
Pokemon Champions, inside Claude on your phone or computer.

## Connect (2 minutes)

### Option 1: Claude app or claude.ai (recommended, works on phone)

1. Open **claude.ai → Settings → Connectors → Add custom connector**.
2. Paste `https://vgc-mcp.onrender.com/mcp` and save. This gives you the
   44 core tools, which cover almost every question. Power users can use
   `https://vgc-mcp.onrender.com/mcp/full` for all 216.
3. Start a new chat and say hi. The connector also appears in the Claude
   phone app once it is added on the web.

The hosted server is free and needs no account or key. It runs on Render's
free tier, and a scheduled ping keeps it awake, so replies usually come back
in a second or two. If one ever takes 30-60 seconds, the server was asleep
(a cold start); try again and it will be quick. To check it is up, open
`https://vgc-mcp.onrender.com/health`.

The same URL works in Claude Desktop (**Settings → Connectors**) and in
Claude Code: `claude mcp add --transport http vgc https://vgc-mcp.onrender.com/mcp`.

### Option 2: ChatGPT

Custom MCP connectors in ChatGPT need developer mode. Menu names change
between releases, but the steps are:

1. **Settings → Apps & Connectors → Advanced settings**, turn on
   **Developer mode**.
2. Create a connector with URL `https://vgc-mcp.onrender.com/mcp` and
   authentication **None**.
3. In a chat, enable it from the composer's tools menu.

### Option 3: Other MCP clients

Clients that support remote Streamable HTTP servers take the URL directly.
Key names vary by client; a typical config is:

```json
{
  "mcpServers": {
    "vgc": { "type": "http", "url": "https://vgc-mcp.onrender.com/mcp" }
  }
}
```

Clients that only run local servers can bridge with `mcp-remote`:
`"command": "npx", "args": ["mcp-remote", "https://vgc-mcp.onrender.com/mcp"]`.
Very old clients that only speak HTTP+SSE can use
`https://vgc-mcp.onrender.com/sse`.

### Option 4: Run it on your own computer (Claude Desktop)

You need Python 3.11 or newer (tick "Add Python to PATH" on Windows).

```bash
git clone https://github.com/MSS23/vgc-mcp.git
cd vgc-mcp
python -m vgc_mcp.setup
```

The setup script installs the package and adds the server to Claude
Desktop's config. Close and reopen Claude Desktop and you're ready.

To edit the config by hand instead, add this to
`%APPDATA%\Claude\claude_desktop_config.json` (Windows) or
`~/Library/Application Support/Claude/claude_desktop_config.json` (Mac):

```json
{
  "mcpServers": {
    "vgc": { "command": "vgc-mcp" }
  }
}
```

If Windows can't find `vgc-mcp`, use the full Python path instead:
`"command": "C:\\Path\\To\\python.exe", "args": ["-m", "vgc_mcp"]`.

---

## How to Use

### Just Ask Naturally

The easiest way to use VGC tools is just asking questions naturally:

| What You Want | Example Question |
|---------------|------------------|
| **Damage calc** | "Does Flutter Mane OHKO Incineroar?" |
| **Build team** | "Help me build a Rain team" |
| **Spreads** | "What does Incineroar need to survive Flutter Mane?" |
| **Compare speed** | "Is my Landorus faster than Tornadus?" |
| **Prep a team** | "Get my team ready for a Regional" + paste |

### Starter prompts

Clients that show MCP prompts (Claude Desktop's attachment menu, for
example) list ready-made starting points: Prepare for Tournament, Explain
Replay, Check Damage, Build Team, Analyze Paste, Optimize Spread, Find
Survival Spread, Check Survival, Compare Speeds and Learn VGC. On the phone,
just type the question instead.

---

## Example Conversations

### Damage Calculation

**You:** Does my Landorus OHKO Incineroar with Earthquake?

**Claude:** Shows damage range, survival %, and the full calculation with both Pokemon's spreads visible.

### Team Building

**You:** I want to build a team around Flutter Mane

**Claude:** Suggests partners like Incineroar (Fake Out support), Landorus (Ground coverage), shows synergies, and helps you build the full team.

### EV Optimization

**You:** What spread should my Amoonguss use to survive Flutter Mane?

**Claude:** Calculates survival benchmarks, shows the minimum EVs needed, and suggests if a different nature could save EVs.

### Analyzing Your Team

**You:** Analyze this team:
```
Flutter Mane @ Choice Specs
Ability: Protosynthesis
EVs: 252 SpA / 4 SpD / 252 Spe
Timid Nature
- Moonblast
- Shadow Ball
- Dazzling Gleam
- Mystical Fire

Incineroar @ Assault Vest
...
```

**Claude:** Checks type coverage, speed tiers, EV efficiency, and suggests improvements.

---

## What Can VGC Tools Do?

### Damage & Combat
- Calculate if you KO a Pokemon
- Find survival EVs for specific threats
- Multi-threat bulk analysis (survive multiple hits)
- Chip damage calculations (hazards, weather, items)

### Team Building
- Suggest Pokemon partners
- Analyze team weaknesses
- Check type coverage
- Lead pair recommendations
- Tournament readiness checker

### Speed Analysis
- Compare speed between Pokemon
- Speed tier visualizer
- Tailwind/Trick Room calculations
- Probability of outspeeding (using Smogon data)

### Spreads (EVs or Champions Stat Points)
- Find efficient spreads for either system
- Nature optimization (save points)
- Bulk calculator with diminishing returns
- Benchmark-based spreads (outspeed X and survive Y)

### Learning VGC
- VGC glossary (EVs, STAB, OHKO, etc.)
- Pokemon explainer (what makes a Pokemon good?)
- Type effectiveness charts
- Build mistake checker

---

## Interactive cards (MCP Apps)

In Claude (web and desktop) and ChatGPT, where MCP Apps is supported, some
answers show up as an interactive card instead of plain text:

- **Damage card** (`render_damage_calc`): both Pokémon with sprites, the
  move and how effective it is, the modifiers applied, an in-game style HP bar
  labelled "HP left" and "Damage", the KO verdict and all 16 rolls. Tap the
  **What-if toggles** (Crit, Helping Hand, Reflect / Light Screen) to see the
  numbers change instantly. Tap a roll to ask about it. Open **Customize
  matchup** to change the move, items, abilities, natures, spreads (Stat
  Points in Champions, EVs in mainline), stat stages (with a "-1 Intimidate"
  shortcut), Tera (mainline only), weather, terrain or single/spread target,
  then tap **Recalculate**. The card reruns the calc and the assistant sees the
  new matchup. If your app can't run tools from a card, it shows the exact
  matchup to ask the assistant for instead. Tap **Survive this hit** to get
  the smallest HP + Defense (or Sp. Def) investment that lives the hit shown,
  for example `19 HP / 32 Def SPs (Careful) -> survives 100%`, then **Apply
  spread** to try it. It keeps your other stats, so it says so when there is
  not enough left. **Ask Claude to optimize** sends the matchup to the chat.
  Pick how safe you want to be first: **100%**, **15/16**, **14/16**,
  **13/16** of the damage rolls, or **Avoid 2HKO** (two hits never KO you,
  counting a Sitrus Berry or Leftovers). If your spread is already bulkier
  than needed, the card says how many points it frees for Speed or offense.
  Add a **Speed target** (for example "Outspeed 90% of Incineroar", taken from
  current Smogon usage, or your own Speed number) and the card reserves Speed
  first, then fits the bulk in what is left, or says it can't do both.
  **KO this target** finds the least Attack / Sp. Atk to OHKO or 2HKO the
  defender, with **Apply attacker spread**. **Check vs meta** runs the
  defender against the top 8 attackers in current usage. Moves and items are
  dropdowns: tap the field or its arrow to see the whole list (common picks
  first, then every move the Pokémon learns or every legal item, including
  its Mega Stones), or type to filter. Abilities are a plain dropdown of that
  Pokémon's own abilities. Use the **Language** menu for English, 日本語,
  Español, 한국어, Français, Deutsch, Italiano, 简体中文 or 繁體中文: every label
  switches at once, and names follow a moment later (if that fails, they
  update on your next recalc). You can also just type Pokémon, moves and
  items in your language.
  **Copy Pokepaste** copies both sets for Showdown's teambuilder and **Copy
  matchup** copies a one-line calc. If the defender has Intimidate, the card
  applies it to the attacker (shown as a badge such as "Intimidate (-1 Atk)" or
  "Defiant (+1 Atk)"); tap **Intimidate** to turn it off, or set the stage
  yourself. A small **Synced to Claude** pill shows
  when the assistant has received your latest change.
  Sprites are animated where Showdown has them, and still if your device asks
  for reduced motion.
- **Team card** (`render_team_card`): your six Pokémon with sprites, items
  and Tera or Mega badges, plus the regulation and whether the team is legal
  (with the reasons if not). Tap a Pokémon to open its nature, EV or Stat
  Point spread, ability and moves.
- **Speed ladder** (`render_speed_tiers`): who moves first, with Normal,
  Tailwind and Trick Room views, Choice Scarf / Booster / Paralysis tags and
  speed ties.

You don't need to ask for a card. The assistant runs the calc first, then
shows the card with a short takeaway. Whatever you tap is passed back to the
assistant, so you can ask "what about that roll?". Clients without MCP Apps
get the same numbers as text.

The cards fit a phone: they stack on narrow screens, buttons are big enough
to tap, and they follow your light or dark theme.

How it's built: the data tools (`calculate_damage_output`,
`validate_team_legality`, `compare_speed`, ...) only return data. The four
`render_*` tools reuse the same engines and only present the result. The only
thing the cards load from the internet is Pokémon sprites from Pokémon
Showdown. When images are blocked, the card shows a local type icon
or a star if the type is unknown. Spread Lab displays each opponent beside
its goal. Select a cell to compare the result with the original build.
The physical and special bulk percentages compare HP times the relevant
defense with your original stats. Check the damage rows for actual moves.
Ask for a double target to apply two attacks in order to one HP bar.
The result shows the entry effects and how many pairs of rolls survive.
Ask for a Speed percentile to use weighted ladder spreads and exclude ties.
Tap a build to carry the goals into a follow-up on compatible hosts.

Select your build and open **Share result**. Choose the checks to include.
Paired attacks count as one check. Preview the link or Discord message.
Your whole selected set stays visible. **Hide opponent sets** is on by
default and leaves species, tested moves, battle conditions and results visible.
Older links retain their original contents. Anyone with a link can read,
edit or forward it without signing in. Results stay frozen when usage changes.
The viewer loads sprites from Pokémon Showdown. Choose **Use still images**
to stop animation. For clients without cards, ask for a link in chat and
name the build and checks to share.

If you opened a raw card file, use **View Incineroar example** to see
a worked result. To run another calculation, open Spread Lab in your assistant.
Each recommended build says why it was offered and what it gives up against
your original: stats lost, goals no longer met and optional goals still missed.
In the damage card choose **Single target** for a lone foe under Psychic
Terrain. Automatic targeting applies the two-target reduction for Expanding
Force when the attacker is grounded and Psychic Terrain is active.

---

## Pasting Teams

You can paste teams in Pokemon Showdown format:

```
Flutter Mane @ Choice Specs
Ability: Protosynthesis
Tera Type: Fairy
EVs: 4 HP / 252 SpA / 252 Spe
Timid Nature
IVs: 0 Atk
- Moonblast
- Shadow Ball
- Dazzling Gleam
- Mystical Fire
```

Or paste a PokePaste URL:
```
https://pokepast.es/abc123
```

Claude will automatically parse and analyze it!

---

## Common Questions

### "Claude doesn't see the VGC tools"

- **Connector:** check it is switched on for the chat (tools menu in the
  message box) and start a new chat after adding it.
- **Claude Desktop:** restart it completely, and check the config file is
  valid JSON (no missing commas or brackets).

### "Python not found" or "Module not found: vgc_mcp"

1. Check the version: `python --version` must be 3.11 or newer.
2. Reinstall from the project folder: `pip install -e .`
3. On Windows, put the full Python path in the config (see above).

### "Calculations seem wrong"

The tool uses the exact Gen 9 damage formula. If results differ from Showdown:
1. Check both Pokemon have the same spread, nature and item.
2. Check weather, terrain, Tera and stat stages match.
3. Remember Pokemon rounding: 0.5 rounds down.

### "What format is this for?"

The default is the **Pokemon Champions** regulation live today (Stat Points:
32 per stat, 66 total, no IVs, Mega Evolution, no Tera). Mainline VGC
Regulations F, G, H and I (EVs: 252 per stat, 508 total) are supported too.
The server picks the format from the Pokemon you mention, or you can just say
"Reg F", "Reg MB" or "Champions". That choice lasts for your chat session
only.

### "Which regulation is live? Is the data up to date?"

Nothing is hard-coded. Every regulation in
[`regulations.json`](../src/vgc_mcp_core/data/regulations.json) has official
start and end dates, and the server uses the one whose window contains today,
so it moves to a new Champions regulation the moment it starts. If a
regulation ends before the next one has been added, the newest one stays the
default. Ask "which regulation are you using?" to see the live one.

Usage numbers come from Smogon's monthly stats for that regulation. Each
answer says which month, format and rating it used, so you can tell if the
data is from last month. New regulations are added as described in
[regulation-updates.md](regulation-updates.md).

---

## Tips for Best Results

1. **Be specific about spreads**: "252 SpA Timid Flutter Mane" gives more accurate results than just "Flutter Mane"

2. **Mention items and abilities**: "Choice Specs Flutter Mane" or "Assault Vest Incineroar"

3. **Use Tera when relevant**: "Tera Fairy Flutter Mane Moonblast"

4. **Paste full teams**: The more context you provide, the better the analysis

5. **Ask follow-up questions**: "What if I use Modest instead?" or "Show me under Tailwind"

---

## Getting Help

- Say "What can you do?" to see all capabilities
- Say "What can you do for damage?" (or team, spreads, speed, learn) for examples
- Check the VGC glossary: "explain [term]"

For bugs or feature requests: https://github.com/MSS23/vgc-mcp/issues

---

## Quick Reference

| Task | Just Say... |
|------|-------------|
| Damage calc | "Does X OHKO Y?" |
| Speed compare | "Is X faster than Y?" |
| Learn term | "What is STAB?" |
| Show help | "What can you do?" |
| Build team | "Help me build a team" |
| Analyze team | "Analyze this team" + paste |

---
name: verify
description: Prove a VGC MCP change works the way a user sees it, by calling tools over HTTP and driving the damage card in Chromium with offline seed data. Use after changing a tool, calc, speed, survival, team import, legality, the HTTP app or a ui:// card, and before saying a change is done.
---

# Verify VGC MCP

Read `.cursor/skills/verify-vgc-mcp/SKILL.md` and follow it. It owns the commands, seed data, proof rules and limits. Feature recipes are in `.cursor/skills/verify-vgc-mcp/features/README.md`.

Gate, before any merge to `dev` (see AGENTS.md "Local gate"):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1
```

User-level proof, from the repo root in Git Bash. Pick a new `<ID>` each run:

```bash
V="python .cursor/skills/verify-vgc-mcp/verify.py"
$V launch --run <ID>
$V doctor --run <ID>
$V call --run <ID> TOOL 'JSON' --expect TEXT   # tool behaviour
$V card --run <ID> --width 390                 # only for damage card changes
$V cleanup --run <ID>
```

Check numbers against your own working or Pokemon Showdown, not against this server's output. The seed data covers only a few species and moves. Say what you did not drive.

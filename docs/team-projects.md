# Private team projects

Save a Showdown paste, regulation, notes and preparation benchmarks across
conversations. The server only saves on request. A snapshot preserves the
supplied text. Saving does not establish legality or verify a matchup.

## Try it in Claude

1. Paste a team and ask “Save this as Regional under Reg M-D. Remember
   that slot 1 should outspeed Garchomp.”
2. In a new conversation using the same private connection, ask “Open
   Regional, show its history and recheck its saved goals.”
3. Ask “Save my revised team as the next version. Keep the same goals.”
4. Ask “Export Regional version 1 as JSON.” The export includes the
   Showdown paste. Save the response somewhere private.
5. To remove every revision, explicitly request deletion of the named
   project. Deletion cannot be undone from the app.

Use the local stdio launcher (vgc-mcp) for a single player. The OS account
owns the data in ~/.vgc-mcp/projects/teams.sqlite3 by default. Anyone using
that account and launcher shares its local projects. VGC_PROJECT_DIR can
point to another private directory.

## Private HTTP deployment

Anonymous HTTP clients cannot read or write projects. A server operator
must configure **both** an absolute VGC_PROJECT_DIR on a persistent volume
and VGC_PROJECT_KEYS. The latter is a JSON object mapping unique,
stable account IDs to lowercase SHA-256 digests of random API keys.
Never recycle an ID for a different player. Rotate a key by replacing
the digest for its existing ID and restarting the service.

Generate a separate secret for each player with a secure random generator
such as Python secrets.token_urlsafe(32). Compute its digest with
hashlib.sha256(token.encode()).hexdigest(). Configure the plaintext token
only in the player's trusted client or authenticated proxy as the
X-VGC-Project-Key header on **every** Streamable HTTP request over HTTPS.
Never put secrets into prompts, tool arguments, logs or repository files.
An existing server-wide bearer requirement still applies separately.
Clients unable to supply this header should use local stdio. An MCP
session ID never grants access to a player's projects.

Use an operator-controlled directory accessible only to the service
account. SQLite stores plaintext inside the protected directory. Use
encrypted storage and restrict backups. Deleting a project does not
remove prior backups, chat history or exports. Run against a single
persistent local disk, not independent ephemeral instances.

## Tool contract

- read_team_project defaults to list. Supply a name for history, load or
  export. Load and export accept a version number and default to latest.
  Export returns a single JSON snapshot as content. It writes no server file.
- save_team_project takes name, regulation, team_paste, optional notes and
  benchmarks_by_slot using the same one-based slots as prepare_team.
  Pass expected_version=0 for a new project and the current version to
  append. Each save is a complete snapshot. Resubmit goals and notes to
  retain them. To restore an earlier version, load it and save its fields
  against the latest version. Reassign goals if team order changed.
- delete_team_project requires the current expected_version. Refresh
  before retrying a conflicting change. Export any revisions you need first.

Each player can keep 500 snapshots in total, up to 100 per project and
64 KiB per snapshot. Each occupied slot supports up to six goals.

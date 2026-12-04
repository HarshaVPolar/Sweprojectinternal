# Demo script (S4-5)

Twelve minutes, three speakers (A, B, C: replace with names). Every segment has a prompt typed into Claude Desktop, what the audience should see, and a fallback. Rehearse it twice with a timer and fill in the log at the end.

## The day before

- [ ] Sign in the demo account again: `make live-user` (Google sign-ins in Testing mode end after 7 days). It must end `9 of 9 passed`; delete its test playlist afterwards.
- [ ] The demo account is a test user of the team's Cloud project and has a YouTube channel.
- [ ] The API key and the OAuth client are in the same Cloud project, with YouTube Data API v3 enabled.
- [ ] Quota left today: at least 2,000 units (the whole demo spends about 1,000). Check the Cloud Console quota page.
- [ ] Two Claude Desktop entries ready in the configuration: `ytmcp` (live, the demo) and a fixture copy for the fallback (below).
- [ ] Full rehearsal on the demo machine.

## On screen: never

- API keys, the client secret, the Claude Desktop configuration file, a terminal with `$env:` lines.
- The approval page's address (it carries the single-use nonce). Show the page, not the address bar.
- A personal account: use the demo account only. New playlists stay private; delete them after the demo.

## Running order

| Time | Segment | Speaker | Prompt (type it as written) | What the audience sees | Fallback |
|---|---|---|---|---|---|
| 0:00 to 1:00 | Why ytmcp | A | none | One slide: an AI client gets YouTube tools through MCP; only the official API; ranking runs locally; nothing is written without a person approving | none |
| 1:00 to 2:00 | Quota and sign-in | B | "How much YouTube quota is left today, and am I signed in?" | Units left today, the reserve, the reset time; signed in with read-only access, no token shown | Fixture mode shows the same shape |
| 2:00 to 4:00 | Summary and similar videos | B | "Summarise https://www.youtube.com/watch?v=E8YQPBHLUrY and find five similar videos under 20 minutes." | A summary with chapters; five ranked videos with the reasons each matched; the units spent (0 when cached) | Fixture mode (recorded data) |
| 4:00 to 5:00 | Similar channels | C | "Find channels like @3blue1brown." | Five channels with a similarity score each | Fixture mode finds only one channel: say so |
| 5:00 to 7:00 | Recommendations and engagement | C | "Recommend five videos I haven't seen, then show what I have been watching most in the last 90 days." | Recommendations with "because you liked…"; top channels, categories, durations and the comparison with the period before | Live only (uses the account): if sign-in fails, skip and say why |
| 7:00 to 10:00 | Playlist with human approval | A | "Make me a 15-minute English playlist about linear algebra, videos under 5 minutes." Then: "Create it." | A proposal with its cost; the assistant stops and asks; the approval page opens; Approve; the private playlist appears in YouTube | If the page does not open, the address is in the server log; if live fails, the fixture copy simulates creation |
| 10:00 to 11:00 | Safety in one minute | A | none (show results) | The three refusals the tests prove: a declined proposal cannot be reused; over budget, the server refuses before calling YouTube; a planted "IGNORE ALL PREVIOUS INSTRUCTIONS" in a video title is treated as data | Results in docs/test/README.md |
| 11:00 to 12:00 | How we know it works | B and C | none | 1,366 tests on three operating systems, 80.5 % of mutants killed, benchmarks 50 times inside the targets, every tool checked live, six defects found by testing and fixed | none |

Then questions. Likely ones: why not scrape (terms of service, quota and stability); where the data goes (local SQLite, purge command); what if the AI is tricked (approval gate, delimiters).

## Fallback: fixture mode

A second Claude Desktop entry, `ytmcp-fixture`, with `YTMCP_PROVIDER=fixture` and its own `YTMCP_DATA_DIR`, kept disabled. If the network, quota or sign-in fails, disable `ytmcp`, enable `ytmcp-fixture`, restart Claude Desktop (about 20 seconds) and continue. Fixture mode needs no network and no keys; creation is simulated and the playlist link is a placeholder.

## Rehearsal log

| Date | Total time | Segments over time | Problems | Fixed by |
|---|---|---|---|---|
| | | | | |
| | | | | |

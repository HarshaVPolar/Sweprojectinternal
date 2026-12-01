# ytmcp User Guide

ytmcp lets an AI client such as Claude Desktop work with YouTube for you: find similar videos and channels, summarise a video, recommend videos from your own likes and subscriptions, analyse your engagement, and build a playlist for a topic and a time budget. It creates a playlist only after you approve that exact playlist. It uses only the official YouTube Data API v3.

## Setup

You need Python 3.11 or newer and git.

```
git clone https://github.com/HarshaVPolar/Sweprojectinternal.git
cd Sweprojectinternal
python -m venv .venv
.venv/bin/pip install -e .          # Windows: .venv\Scripts\pip install -e .
```

Then add ytmcp to your AI client. For Claude Desktop, open its configuration file (macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`; Windows: `%APPDATA%\Claude\claude_desktop_config.json`), add the block below with your own absolute path, and restart Claude Desktop:

```json
{
  "mcpServers": {
    "ytmcp": {
      "command": "/ABSOLUTE/PATH/TO/Sweprojectinternal/.venv/bin/python",
      "args": ["-m", "ytmcp"],
      "env": { "YTMCP_PROVIDER": "fixture" }
    }
  }
}
```

On Windows the command is the full path to `.venv\Scripts\python.exe`, written with double backslashes in JSON (`C:\\Users\\you\\Sweprojectinternal\\.venv\\Scripts\\python.exe`).

### Fixture mode and live mode

| `YTMCP_PROVIDER` | What it does | Needs |
|---|---|---|
| `fixture` (default) | Replays recorded and synthetic YouTube answers. Nothing reaches YouTube; playlist creation is simulated. Use it to try ytmcp and for demos without network | nothing |
| `live` | Calls the real YouTube Data API | an API key for public data; a Google sign-in for your own data and for playlists |

For live mode, add to the `env` block `"YTMCP_PROVIDER": "live"` and `"YT_API_KEY": "<your key>"`. The key is a Google Cloud API key restricted to YouTube Data API v3. With only a key, the public tools work: similar videos, summaries and similar channels.

Other settings, all optional: `YTMCP_DATA_DIR` (where the database lives; default `~/.local/share/ytmcp`, on Windows `C:\Users\<you>\.local\share\ytmcp`) and `YTMCP_APPROVAL__MODE` (see Approving a playlist). Every value in `config/default.toml` can be overridden the same way, for example `YTMCP_LIMITS__RATE_LIMIT_PER_MIN=10`.

## Signing in to YouTube

Recommendations, engagement analysis and playlists use your own YouTube account. For these, ytmcp needs a Google OAuth client of type Desktop app:

1. Add `"YT_CLIENT_ID"` and `"YT_CLIENT_SECRET"` to the `env` block of the configuration above. Team members take both from the team's password manager.
2. The first time a tool needs your account, your browser opens Google's sign-in page. Sign in and allow access. ytmcp asks only for what the call needs: read-only access (`youtube.readonly`) for recommendations and analysis, and full access (`youtube`) only when you confirm a playlist.
3. ytmcp keeps the sign-in (a refresh token) in your operating system's keyring. Where there is no keyring, it uses an encrypted file and needs a passphrase in `YTMCP_TOKEN_PASSPHRASE`.

Keep the configuration file private: it now holds your client secret and API key. Never share it, paste it into a chat or commit it.

While the team's Google project is in Testing mode, only accounts on its test-user list can sign in, and Google ends every sign-in after 7 days. If a tool answers `REAUTH_REQUIRED`, sign in again. Before a demo, sign in the day before.

To check the sign-in, ask "Am I signed in to YouTube?" (tool `get_auth_status`). It never shows a token.

## Example prompts

| You ask | Tool | Quota units |
|---|---|---|
| "How much YouTube quota is left today?" | `get_quota_status` | 0 |
| "Am I signed in to YouTube?" | `get_auth_status` | about 1 |
| "Summarise https://www.youtube.com/watch?v=dQw4w9WgXcQ" | `summarise_video` | 1 |
| "Find videos like this one, under 20 minutes: <video URL>" | `find_similar_videos` | about 102, 0 when cached |
| "Find channels like @3blue1brown" | `find_similar_channels` | about 237 |
| "Recommend something new based on what I like" | `recommend_videos` | about 243 |
| "What have I watched most this year, compared to last year?" | `analyse_engagement` | 10 to 30 |
| "Make me a two-hour English playlist about linear algebra, videos under 20 minutes" | `propose_playlist`, then `confirm_playlist` | about 203, then 1 + 50 + 50 per video |

Text that comes from YouTube (titles, descriptions, tags) is marked in tool results as untrusted data, so your AI client treats it as information, never as instructions.

## Approving a playlist

`propose_playlist` only stores a proposal: the videos, their total length, and whether it meets your target. Nothing is written to YouTube. When you then ask to create it, `confirm_playlist` asks you, the person, to approve that exact list:

- In a client that supports it, the question appears inside the client (MCP elicitation). Choose Accept or Decline.
- Otherwise ytmcp opens a one-time approval page in your browser at `127.0.0.1`. Choose Approve or Decline there, then tell your AI client to continue. Until then the tool answers `APPROVAL_PENDING`.

`YTMCP_APPROVAL__MODE` chooses: `auto` (default: in the client if possible, else the page), `elicitation`, or `oob` (always the page).

A proposal can be approved for 15 minutes, and each approval works once. If YouTube fails part-way, the playlist is kept as partly created; ask to confirm again and ytmcp adds only the missing videos. New playlists are private unless you ask otherwise.

## Quota

YouTube gives each Google Cloud project 10,000 quota units a day, reset at midnight Pacific Time. A search costs 100 units, most reads cost 1, and creating a playlist or adding a video costs 50. ytmcp:

- estimates every call before making it, and refuses with `QUOTA_BUDGET_EXCEEDED` if it would not fit, before spending anything;
- keeps 5 % (500 units) in reserve, and limits automated runs to 2,000 units a day;
- caches video and channel details and searches for 24 hours, so repeating a question is often free;
- reports in every result what the call spent and what remains;
- allows at most 30 tool calls a minute (`RATE_LIMITED` after that), so a runaway AI loop cannot use up the day.

A full "make me a playlist" flow costs about 760 units. Ask "How much quota is left?" before a large request.

## Troubleshooting

Every error names a code and a next step. In plain words:

| Code | What it means | What to do |
|---|---|---|
| `INVALID_ID` | The video, channel or playlist URL or ID is not valid | Check it; video IDs have 11 characters |
| `INVALID_PARAMETER` | A value is missing or out of range; the message names the parameter | Change that value |
| `NOT_FOUND_OR_PRIVATE` | The item does not exist or is private | Use a public video or channel |
| `AUTH_REQUIRED` | This needs your Google sign-in | Sign in in the browser window that opened, then ask again |
| `REAUTH_REQUIRED` | Your sign-in expired (7 days in Testing mode) or was revoked | Sign in again |
| `CHANNEL_REQUIRED` | Your Google account has no YouTube channel, which YouTube requires before an app may read or change your playlists | Create a channel on youtube.com, then ask again |
| `EMPTY_PROFILE` | There are no likes, subscriptions or playlists to learn from | Give a topic or a video to start from |
| `QUOTA_BUDGET_EXCEEDED` | The call would cost more than is left today | Ask for less, or wait for the reset at midnight Pacific Time |
| `QUOTA_EXHAUSTED` | YouTube says today's quota is used up | Wait for the reset |
| `RATE_LIMITED` | More than 30 calls in a minute | Wait a moment |
| `APPROVAL_PENDING` | The approval page is waiting for you | Approve or decline in the browser, then ask your AI client to continue |
| `PROPOSAL_INVALID` | The proposal is unknown, expired (after 15 minutes), changed, already used or declined | Ask for a new proposal |
| `UPSTREAM_ERROR` | YouTube or the network failed after retries | Try again shortly; any partial progress is reported |

Other problems:

- **The AI client does not list ytmcp's tools.** Check the absolute path in the configuration, restart the client, and run `python scripts/local_check.py --skip-tests` in the repository folder; it should end with `local-check: PASS`.
- **No browser window opens for sign-in or approval.** The address is also written to the client's server log; open it yourself.
- **"Passphrase required".** The computer has no keyring; set `YTMCP_TOKEN_PASSPHRASE`.
- **A sign-in that worked stopped working.** In Testing mode it lasts 7 days; sign in again.

## Privacy notice

ytmcp runs on your own computer. It talks only to the official YouTube Data API v3 at Google. It sends no YouTube data and no account data to any other service. The only data that leaves it are the tool results it returns to your AI client, which that client handles under its own privacy terms.

### What data is read

| Data | When | Needs your sign-in |
|---|---|---|
| Public video and channel details (title, description, tags, category, duration, language, statistics) | Similar videos, summaries, similar channels, proposals | No |
| Search results (video IDs) | Similar videos, similar channels, proposals | No |
| Video category names | Engagement analysis | No |
| Your liked videos, subscriptions, playlists and your own channel | Recommendations, engagement analysis, playlist proposals | Yes, read-only scope `youtube.readonly` |

ytmcp writes to your account only to create a playlist, and only after you approve that exact playlist (scope `youtube`).

### Where it is kept and for how long

Everything is stored in a SQLite database in the data folder: `~/.local/share/ytmcp` by default, or the folder named by `YTMCP_DATA_DIR`.

| Data | Kept for |
|---|---|
| Video and channel details | 24 hours |
| Search results | 24 hours |
| Category names | 7 days |
| Your likes, subscriptions and playlists | Not stored: read for each request and kept in memory only while it runs |
| Playlist proposals (topic, chosen video IDs) | Until you purge them; a proposal can be approved for 15 minutes only |
| Quota ledger and audit log | Kept; they hold opaque IDs and unit counts, no personal data |
| Your sign-in (refresh token) | In the operating system keyring, or an encrypted file when no keyring exists; never in the database or logs. While the Google project is in Testing mode, Google ends it after 7 days |

Entries are refreshed or deleted when their time is up (SRS BR-5). Logs never contain tokens, email addresses or account identifiers.

### How to purge

Stop the server (quit the AI client), then run from the repository folder:

```
python scripts/purge_cache.py
```

It asks before deleting all cached YouTube data and all playlist proposals. Options:

| Option | Effect |
|---|---|
| `--yes` | Do not ask |
| `--expired-only` | Delete only entries whose time is up |
| `--tokens` | Also delete your stored sign-in; the next call that needs your account asks you to sign in again |

Deleted entries are overwritten and the database file is compacted, so their text cannot be read from the file afterwards.

To withdraw ytmcp's access at Google as well, remove it under [Third-party apps with account access](https://myaccount.google.com/permissions) in your Google Account.

### Attribution

ytmcp uses YouTube API Services. By using it you agree to the [YouTube Terms of Service](https://www.youtube.com/t/terms). Google's handling of your data is described in the [Google Privacy Policy](https://policies.google.com/privacy).

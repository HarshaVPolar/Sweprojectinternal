# ytmcp User Guide

The setup, sign-in, example prompt and troubleshooting sections are written in H5 and S4-3. This file starts with the privacy notice required by SRS section 6.4 and NFR-CMP-1.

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

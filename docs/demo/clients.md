# Two MCP clients in fixture mode (S4-4)

The whole demo runs in fixture mode (`YTMCP_PROVIDER=fixture`): recorded and synthetic YouTube data, no network, no keys, no quota. Two independent clients are set up and checked on 2026-12-04.

## 1. Claude Desktop (Python MCP SDK on the server, Anthropic's client)

Configuration as in docs/user/guide.md (Setup), with its own data folder:

```json
"ytmcp": {
  "command": "C:\\Users\\<you>\\...\\Sweprojectinternal\\.venv\\Scripts\\python.exe",
  "args": ["-m", "ytmcp"],
  "env": { "YTMCP_PROVIDER": "fixture", "YTMCP_DATA_DIR": "C:\\Users\\<you>\\ytmcp-fixture" }
}
```

Checked: all 9 tools load; the four video-to-playlist skill evals pass (skills/video-to-playlist/evals/, results 2026-12-01 and 2026-12-04); approval goes through the loopback page because this client has no elicitation.

## 2. MCP Inspector (Node.js MCP SDK, the official debugging client)

Needs Node.js. `npx` downloads the Inspector the first time. On Windows, if npm reports `ENOENT ... AppData\Roaming\npm`, create that empty folder once.

Command line (what was checked):

```
npx -y @modelcontextprotocol/inspector@latest --cli <path to .venv python> -m ytmcp -e YTMCP_PROVIDER=fixture -e YTMCP_DATA_DIR=<a data folder> --method tools/list
npx -y @modelcontextprotocol/inspector@latest --cli <...same...> --method tools/call --tool-name summarise_video --tool-arg video=E8YQPBHLUrY
npx -y @modelcontextprotocol/inspector@latest --cli <...same...> --method resources/list
```

Checked with Inspector 2.17.0: 9 tools listed, `summarise_video` and `propose_playlist` answer `ok: true` (proposal state PROPOSED), resources listed.

In a browser, for showing the raw tool schemas and results during the demo or the questions:

```
npx -y @modelcontextprotocol/inspector@latest <path to .venv python> -m ytmcp
```

Set `YTMCP_PROVIDER=fixture` in the Inspector's environment panel, connect, then open Tools or Resources. The Inspector does not support confirming a playlist with a human in the loop the way an AI client does; use it to show the interface, and Claude Desktop for the approval flow.

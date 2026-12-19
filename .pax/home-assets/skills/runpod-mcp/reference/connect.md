---
concepts: [api-key]
---

# Connecting the Runpod MCP server

> **With a user present, connect with OAuth.** "Sign in with Runpod" needs no key on disk and
> covers MCP work. OAuth authenticates the MCP *only*, so get a `RUNPOD_API_KEY` later, when
> a task reaches a CLI-only step (see
> [Which credential, when](../../runpod-usage/reference/getting-started.md#which-credential-when-agents)).

**Hosted + OAuth (default)**: add the server to `~/.config/pydantic-ai-pax/mcp.json` (or use
`/mcp install` in Pax):

```json
{
  "servers": {
    "runpod": {"type": "http", "url": "https://mcp.runpod.io/"}
  }
}
```

Then run `/mcp auth runpod` in Pax and approve the sign-in in the browser.

If sign-in fails with `redirect_uri is not allowed`, use an API key instead (below).

**Hosted + API key**: for no user in the loop, or when OAuth is unavailable. The same key
also unlocks runpodctl + flash:

```json
{
  "servers": {
    "runpod": {
      "type": "http",
      "url": "https://mcp.runpod.io/",
      "headers": {"Authorization": "Bearer ${RUNPOD_API_KEY}"}
    }
  }
}
```

**Local (stdio)** — runs the server as a subprocess with your key:

```json
{
  "servers": {
    "runpod": {
      "type": "stdio",
      "command": "npx",
      "args": ["-y", "@runpod/mcp-server@latest"],
      "env": {"RUNPOD_API_KEY": "YOUR_KEY"}
    }
  }
}
```

After connecting, run `/mcp restart runpod` and confirm `/mcp status runpod` shows the tools;
they appear in the session.

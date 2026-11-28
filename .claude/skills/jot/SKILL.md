---
name: jot
title: Jot Lifecycle
owner: Automation Guild
last_reviewed: '2026-11-28'
status: active
id: 01a221fd8deb7658b90c379b4c4c96ba
category: automation
description: >-
  "Show jot inbox vitals and drive the jot lifecycle — drain, add, list, show,
  edit, done, reopen, search and resurface — when the user asks what is queued
  in the jot store, wants to capture a quick note, or wants a jot resolved.
  Backed by the mahavishnu_jot_* MCP tools."
---

# Jot

The jot store is a durable, append-only scratchpad for short-lived notes.
This skill maps what the user wants to the MCP tool that does it.

## When to use

- "What's in the jot inbox?" / "show jot vitals" → `mahavishnu_jot_vitals`
- "What should I deal with next?" / "drain the jot inbox" → `mahavishnu_jot_drain`
- "Note this down" / "add a jot" → `mahavishnu_jot_add`
- "Show my jots" / "what's open?" → `mahavishnu_jot_list`
- "Show jot <handle>" → `mahavishnu_jot_show`
- "Change that jot" → `mahavishnu_jot_edit`
- "That jot is done" / "close it out" → `mahavishnu_jot_done`
- "Actually, reopen it" → `mahavishnu_jot_reopen`
- "Find the jot about X" → `mahavishnu_jot_search`
- "What jots are relevant to this?" → `mahavishnu_jot_resurface`

## Former `/jot` subcommands → MCP tools

The `/jot` slash command was retired as a 1:1 wrapper over the jot CLI. The
CLI it wrapped is exposed as MCP tools, which any MCP-capable harness can
call.

| Former `/jot` subcommand | MCP tool | What it does |
|---|---|---|
| `vitals` | `mcp__mahavishnu__mahavishnu_jot_vitals` | Inbox counts (open/done) |
| `drain` | `mcp__mahavishnu__mahavishnu_jot_drain` | Drain candidates ranked for dispatch/defer/done/delete/skip |
| `add` | `mcp__mahavishnu__mahavishnu_jot_add` | Capture a new jot from text |
| `list` | `mcp__mahavishnu__mahavishnu_jot_list` | List jots, newest first, with an optional status filter |
| `show` | `mcp__mahavishnu__mahavishnu_jot_show` | Show one jot by handle (full id, short id, or unambiguous substring) |
| `edit` | `mcp__mahavishnu__mahavishnu_jot_edit` | Edit a jot's text |
| `done` | `mcp__mahavishnu__mahavishnu_jot_done` | Mark a jot done |
| `reopen` | `mcp__mahavishnu__mahavishnu_jot_reopen` | Reopen a done jot |
| `search` | `mcp__mahavishnu__mahavishnu_jot_search` | Lexical search across jots |
| `resurface` | `mcp__mahavishnu__mahavishnu_jot_resurface` | Surface jots relevant to a trigger and context |

## Tools the old command never exposed

These five have no `/jot` subcommand — they were reachable only over MCP,
and are the reason the wrapper was worth retiring.

| MCP tool | What it does |
|---|---|
| `mcp__mahavishnu__mahavishnu_jot_defer` | Defer a jot until a later time |
| `mcp__mahavishnu__mahavishnu_jot_delete` | Delete a jot |
| `mcp__mahavishnu__mahavishnu_jot_dispatch` | Dispatch a jot to a workflow |
| `mcp__mahavishnu__mahavishnu_jot_retry` | Retry a failed dispatch |
| `mcp__mahavishnu__mahavishnu_jot_export_markdown` | Export the jot board as markdown |

## Parameters

The tools, not this skill, carry the parameters. Read each tool's schema
before calling it — the accepted arguments, their defaults, and their
types are defined by the MCP tool signature, not by this file.

# Tandem

One small MCP server that lets your AI coding agents ask each other.

Claude Code, Antigravity (`agy`), Grok and a local Ollama model each get the same set of tools: ask another model, put one question to all of them at once, get a cold review, debate a plan, or hand off a scoped edit. Every call that reaches a model is written to a hash-chained ledger and signed with a key that belongs to that model's seat, so there is a tamper-evident record of which model was asked, when, and for which project.

It is three small Python files with no dependencies. It runs on the system Python (3.9 or later) on macOS and Linux, and needs OpenSSH's `ssh-keygen` (with `-Y` signing, OpenSSH 8.1 or later) for the ledger. Windows is not supported natively.

## Why

One model reviewing its own work tends to agree with itself. A second model from a different lab catches different mistakes. Tandem makes that second opinion one tool call away from whichever agent you happen to be working in, and keeps a record of it.

## Tools

| Tool | What it does |
|---|---|
| `ask_claude`, `ask_agy`, `ask_grok` | Ask one other cloud agent. Claude and Antigravity run read-only in your project folder. Grok is called over the xAI API and cannot read files, so put the context in the prompt. |
| `ask_ollama` | Ask a local Ollama model. Free and private, and much weaker. Cloud-hosted Ollama models are refused. |
| `panel` | The same question to every other seat at once, answers side by side. |
| `review` | A cold pass or fail review by another model, prompted to refute. It sees the task and the finished work, never your reasoning. |
| `plan_debate` | Another model critiques a plan and a fresh copy of the host revises it, up to 3 rounds. |
| `delegate_edit` | Hand a small coding task to another agent. It works in a separate git worktree on a new `tandem/` branch. Nothing is committed or merged. |
| `local_search` | Search a folder by meaning using local Ollama embeddings. Nothing leaves the machine. |

A host never gets a tool that calls itself: Claude Code is not offered `ask_claude`, and so on.

Each seat call is prefixed with a short project brief for that call's folder: overlay, then the now-file, then the VWR profile. Unknown folders stay unknown. Print a brief with `python3 tandem_mcp.py --brief /path/to/project`. Specialty leads live in `projects/leads.json`. Your own overlays (`projects/overlays.json`) and now-files (`projects/now/<slug>.md`) are optional, stay on your machine and are ignored by git. They are only read for a folder that a Verified Work Record project claims, and `<slug>` is that project's slug there. Without Verified Work Record the brief carries the leads and says the folder is unclaimed.

## Set up

You need two cloud agents to get everything: [Claude Code](https://claude.com/claude-code) and Antigravity CLI (`agy`). `review`, `plan_debate` and `delegate_edit` always go to one of those two (Antigravity when Claude Code is the host, Claude Code otherwise) and fail if it is not installed. Under a Grok host, `plan_debate` also needs the xAI key, because Grok does the revising. An xAI API key and [Ollama](https://ollama.com) are optional extra seats: with only those, `ask_grok`, `ask_ollama`, `panel` and `local_search` still work.

```sh
git clone https://github.com/jbhyphy/tandem.git
```

Then register the server in each client, with `--host` set to that client's name. Use absolute paths.

**Claude Code**

```sh
claude mcp add --scope user tandem -- /usr/bin/python3 /path/to/tandem/tandem_mcp.py --host claude
```

**Antigravity** (`~/.gemini/config/mcp_config.json`)

```json
{
  "mcpServers": {
    "tandem": {
      "command": "/usr/bin/python3",
      "args": ["/path/to/tandem/tandem_mcp.py", "--host", "agy"]
    }
  }
}
```

**Grok** (`~/.grok/config.toml`)

```toml
[mcp_servers.tandem]
command = "/usr/bin/python3"
args = ["/path/to/tandem/tandem_mcp.py", "--host", "grok"]
enabled = true
tool_timeout_sec = 600
```

**Anything else that speaks MCP over stdio**: register it with `--host cli`, which offers every seat.

For Grok, set `XAI_API_KEY` in the environment. For Ollama, pull a model yourself (`ollama pull qwen2.5:0.5b`, and `ollama pull nomic-embed-text` for `local_search`). Tandem never downloads models.

## Tell each agent when to use it

Registering the server only makes the tools available. To have an agent reach for them, give it a standing rule. `clients/tandem-rule.md` is the one this project uses: copy it into each client's rules file (`~/.claude/CLAUDE.md`, `~/.gemini/config/rules/`, `~/.grok/rules/`) and replace `<NAME>`.

The rule is tiered. Calling every model on every turn burns the daily allowance and adds a wait to small answers, so the panel is for:

- big decisions and trade-offs with more than one defensible answer
- plans for multi-file or risky work
- anything still stuck after one real attempt
- security, auth, payments, secrets and data-loss questions
- any change you could not undo in a minute

A review is for anything that ships. Small edits, lookups and follow-ups skip tandem.

## The ledger

Every call that reaches a model, answered or failed, is one line in `ledger/ledger.jsonl`. A call refused before it starts (the agent is not installed, or its daily ceiling is reached) may leave no line. Each line carries the hash of the line before it and a signature made with that model seat's own Ed25519 key (created on first use with `ssh-keygen`). Check the whole chain with:

```sh
python3 tandem_mcp.py --verify
```

The ledger stores a SHA-256 hash of the prompt and of the answer, not their text, along with the folder, project, model, token counts and any error text. Two limits to know:

- The prompt hash is not guaranteed to equal a hash of your prompt alone. It usually covers the prompt with the project brief and any wrapper the tool adds, a system prompt passed to `ask_ollama` or `ask_grok` is not included in it, and `delegate_edit` hashes the task without its wrapper.
- When a call fails, the error text can quote up to a few hundred characters of what the agent replied.

The ledger also names your folders and projects, so it is ignored by git and should stay that way.

The ledger's latest state is also noted in `~/.tandem/anchor.json` (`TANDEM_ANCHOR`), so a swapped or truncated ledger is caught. One consequence: two clones under the same home folder share that anchor, and once both have made calls, `--verify` fails in each. Give each clone its own `TANDEM_ANCHOR`, or set `TANDEM_LEDGER_DIR`, which keeps the anchor inside that folder.

## Safety limits

- Cloud agents are called read-only. They can read files and answer. They cannot edit, run commands or send anything. The one exception is `delegate_edit`, where the other agent may write, and only inside its own worktree.
- An agent that was itself called through tandem cannot call another cloud agent, so two agents cannot loop on each other.
- Each cloud seat has a daily call ceiling (40 by default), so a runaway agent cannot spend another one's plan. The local Ollama seat has no ceiling.
- `delegate_edit` only works inside a git repository and only ever writes to a separate worktree.
- `local_search` skips files that look like secrets.

## Settings

Set these in the environment, or in a `tandem.local.json` file beside the script (see `tandem.local.example.json`). The environment wins.

| Name | Default | Meaning |
|---|---|---|
| `TANDEM_DAILY_CALLS` | `40` | Calls allowed per cloud seat per day |
| `TANDEM_TIMEOUT` | `300` | Seconds to wait for one agent |
| `TANDEM_OLLAMA_MODEL` | `qwen2.5:0.5b` | Local model for `ask_ollama` |
| `TANDEM_EMBED_MODEL` | `nomic-embed-text` | Local model for `local_search` |
| `TANDEM_GROK_MODEL` | `grok-4.7` | Model for `ask_grok` |
| `TANDEM_AGY_MODEL` | `gemini-4-hydrogen-medium` | Model for `ask_agy` |
| `TANDEM_LEDGER_DIR` | `ledger/` beside the script | Where the ledger and keys live |
| `TANDEM_ANCHOR` | `~/.tandem/anchor.json`, or `anchor.json` inside `TANDEM_LEDGER_DIR` when that is set | Where the ledger's latest state is noted |
| `TANDEM_SCRATCH` | (unset) | A folder that must hold all temp files and worktrees. If set and missing, tandem stops instead of writing elsewhere |
| `TANDEM_WORKTREES` | `~/.tandem/tandem-worktrees`, or `tandem-worktrees` inside `TANDEM_SCRATCH` when that is set | Where `delegate_edit` puts its worktrees |
| `TANDEM_XAI_KEYCHAIN` | (unset) | macOS Keychain items to try for the xAI key, as `service:account`, comma separated |
| `TANDEM_VWR_DIR` | `~/.vwr/app` | A Verified Work Record checkout (optional, below) |
| `TANDEM_VWR_CHANNEL` | `http://127.0.0.1:4400` | Verified Work Record's local recording channel |

## Verified Work Record

Tandem was built alongside [Verified Work Record](https://vwrec.com), a signed record of how AI was involved in a piece of work. The two fit together: when a Verified Work Record checkout is present, every tandem call is also filed under the right project in your work record, and local Ollama and Grok calls go through its recording channel so no turn goes unseen. That is why every model tool takes a `cwd` (`local_search` takes a `path`).

Tandem works without it. If you want a public, checkable record of your AI-assisted work rather than a ledger that only lives on your machine, start at **[vwrec.com](https://vwrec.com)**.

## Adding another model

A new seat is not picked up from one place yet. In `tandem_mcp.py`:

1. Write an `ask_<name>` function that takes `args` and returns text, calls `check_daily_cap("<name>")` and calls `record()` with its own signer name.
2. Add it to `SEATS`, `NAMES` and, for a cloud model, `CLOUD_SEATS`.
3. Add its `ask_<name>` tool to the tool list and to `SELF_TOOL`, so the new host is not offered a tool that calls itself.
4. Add it to the fixed list in `panel_members()` so it joins `panel`, and to the tool names `check_daily_cap` counts.
5. Add it to the seats `ledger_ready()` makes keys for.
6. Register the server in the new client with `--host <name>` and give that client the rule in `clients/tandem-rule.md`.

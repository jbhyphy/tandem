# Tandem

One small MCP server that lets your AI coding agents ask each other.

Claude Code, Antigravity (`agy`), Grok, a local Ollama model, a free hosted open model, and other MCP clients such as Codex, OpenCode and Gemini CLI each get the same set of tools: ask another model, put one question to all of them at once, get a cold review, debate a plan, or hand off a scoped edit. Every call that reaches a model is written to a hash-chained ledger and signed with a key that belongs to that model's seat, so there is a tamper-evident record of which model was asked, when, and for which project.

It is four small Python files with no dependencies. It runs on the system Python (3.9 or later) on macOS and Linux, and needs OpenSSH's `ssh-keygen` (with `-Y` signing, OpenSSH 8.1 or later) for the ledger. Windows is not supported natively.

## Why

One model reviewing its own work tends to agree with itself. A second model from a different lab catches different mistakes. Tandem makes that second opinion one tool call away from whichever agent you happen to be working in, and keeps a record of it.

## Tools

| Tool | What it does |
|---|---|
| `ask_claude`, `ask_agy`, `ask_grok` | Ask one other cloud agent. Claude and Antigravity run read-only in your project folder. Grok is called over the xAI API and cannot read files, so put the context in the prompt. |
| `ask_ollama` | Ask a local Ollama model. Free and private, and much weaker. Cloud-hosted Ollama models are refused. |
| `ask_open` | Ask a free hosted open model: NVIDIA first, then Groq, then Cerebras, whichever has a key. It cannot read files. Not private (see [The open seat](#the-open-seat)). |
| `panel` | The same question to every other seat at once, answers side by side. The open seat joins only when `TANDEM_OPEN_PANEL=1`. |
| `review` | A cold pass or fail review by another model, prompted to refute. It sees the task and the finished work, never your reasoning. |
| `plan_debate` | Another model critiques a plan and a fresh reviser answers, up to 3 rounds. The host revises when it is Claude, Antigravity or Grok. Any other host uses Antigravity, unless Antigravity is the critic, in which case Claude revises. |
| `delegate_edit` | Hand a small coding task to another agent. It works in a separate git worktree on a new `tandem/` branch. Nothing is committed or merged. |
| `local_search` | Search a folder by meaning using local Ollama embeddings. Nothing leaves the machine. |

A host never gets a tool that calls itself: Claude Code is not offered `ask_claude`, and so on.

Each seat call is prefixed with a short project brief for that call's folder: overlay, then the now-file, then the VWR profile. Unknown folders stay unknown. Print a brief with `python3 tandem_mcp.py --brief /path/to/project`. Specialty leads live in `projects/leads.json`. Your own overlays (`projects/overlays.json`) and now-files (`projects/now/<slug>.md`) are optional, stay on your machine and are ignored by git. They are only read for a folder that a Verified Work Record project claims, and `<slug>` is that project's slug there. Without Verified Work Record the brief carries the leads and says the folder is unclaimed.

## Set up

You need two cloud agents to get everything: [Claude Code](https://claude.com/claude-code) and Antigravity CLI (`agy`). `review`, `plan_debate` and `delegate_edit` always go to one of those two (Antigravity when Claude Code is the host, Claude Code otherwise) and fail if it is not installed. Under a Grok host, `plan_debate` also needs the xAI key, because Grok does the revising. An xAI API key, [Ollama](https://ollama.com) and a free open-model key are optional extra seats: with only those, `ask_grok`, `ask_ollama`, `ask_open`, `panel` and `local_search` still work.

```sh
git clone https://github.com/jbhyphy/tandem.git
```

Then register the server in each client, with `--host` set to that client's name. Use absolute paths.

**Claude Code**

```sh
claude mcp add --scope user tandem -- /usr/bin/python3 /path/to/tandem/tandem_mcp.py --host claude
```

Then set `"timeout": 3600000` on that server in `~/.claude.json`.

**Antigravity** (`~/.gemini/config/mcp_config.json`)

```json
{
  "mcpServers": {
    "tandem": {
      "command": "/usr/bin/python3",
      "args": ["/path/to/tandem/tandem_mcp.py", "--host", "agy"],
      "timeoutSeconds": 3600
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
tool_timeout_sec = 3600
```

`plan_debate` can run for several seat calls in a row. Each call can wait 300 seconds (a Grok call over HTTP up to 900), then up to 10 more while the process is stopped, and Antigravity may spend 20 seconds checking its allowance and then retry an empty answer once. Three rounds on a Claude host can therefore run past 2600 seconds. Give each client 3600 seconds, or the matching millisecond value, so a debate is not cut off while those calls are still running. Antigravity's default tool timeout is 180 seconds, so set `timeoutSeconds` on its tandem entry. Claude Code's default tool timeout is long, but a stdio call with no progress stops after 30 minutes unless that server sets a longer `timeout` in milliseconds.

**Codex**

```sh
codex mcp add tandem -- /usr/bin/python3 /path/to/tandem/tandem_mcp.py --host codex
```

Then set `tool_timeout_sec = 3600` under `[mcp_servers.tandem]` in `~/.codex/config.toml`. Put the standing rule in `~/.codex/AGENTS.md`. Session start can run `python3 /path/to/tandem/session_brief.py --codex` from `~/.codex/hooks.json`. Codex skips a new hook until you trust it with `/hooks`.

**OpenCode**

```sh
opencode mcp add tandem --global -- /usr/bin/python3 /path/to/tandem/tandem_mcp.py --host opencode
```

Put the standing rule in `~/.config/opencode/AGENTS.md`. Set `"codemode": false` on the tandem server so the tools appear as `tandem_<tool>` on the model's own tool list. Set the server `timeout.execution` to `3600000`. OpenCode has no session-start hook, so load `clients/opencode-brief` as a plugin if you want the project brief on each primary model call.

**Gemini CLI**

```sh
gemini mcp add -s user --timeout 3600000 tandem -- /usr/bin/python3 /path/to/tandem/tandem_mcp.py --host gemini
```

Put the standing rule in `~/.gemini/GEMINI.md`. Antigravity also reads that file, so the rule should tell Antigravity to follow `~/.gemini/config/rules/tandem.md`. Session start can run `python3 /path/to/tandem/session_brief.py --gemini` from the `hooks` block in `~/.gemini/settings.json`. Gemini CLI folder trust is on by default: an untrusted folder does not load MCP servers, hooks, or `GEMINI.md`. Trust the project folder, or start that session with `--skip-trust`. Keep Antigravity on `--host agy` in `~/.gemini/config/mcp_config.json`.

**Cursor**, if that app is installed: register the same server in `~/.cursor/mcp.json` with `--host cursor`, and put the standing rule in `~/.cursor/rules/`. Cursor has no session-start brief in this setup. The rule can tell it to print one with `python3 tandem_mcp.py --brief <folder>`.

**Anything else that speaks MCP over stdio**: register it with `--host cli`, which offers every seat.

For Grok, set `XAI_API_KEY` in the environment. For the open seat, set at least one of `NVIDIA_API_KEY`, `GROQ_API_KEY` or `CEREBRAS_API_KEY` (each provider gives a free key). For Ollama, pull a model yourself (`ollama pull qwen2.5:0.5b`, and `ollama pull nomic-embed-text` for `local_search`). Tandem never downloads models.

## Tell each agent when to use it

Registering the server only makes the tools available. To have an agent reach for them, give it a standing rule. `clients/tandem-rule.md` is the one this project uses: copy it into each client's rules file (`~/.claude/CLAUDE.md`, `~/.gemini/config/rules/`, `~/.grok/rules/`, `~/.codex/AGENTS.md`, `~/.config/opencode/AGENTS.md`, `~/.gemini/GEMINI.md`, `~/.cursor/rules/`) and replace `<NAME>`.

The rule is tiered. Calling every model on every turn burns the daily allowance and adds a wait to small answers, so the panel is for:

- big decisions and trade-offs with more than one defensible answer
- plans for multi-file or risky work
- anything still stuck after one real attempt
- security, auth, payments, secrets and data-loss questions
- any change you could not undo in a minute

A review is for anything that ships, and for any review you ask for (code, project, business or plan): the seat does its own pass, then calls `review` on the work itself. Small edits, lookups and follow-ups skip tandem.

## The ledger

Every call that reaches a model, answered or failed, is one line in `ledger/ledger.jsonl`. A call refused before it starts (the agent is not installed, its allowance is used up, or one of tandem's own limits is reached) may leave no line. Each line carries the hash of the line before it and a signature made with that model seat's own Ed25519 key (created on first use with `ssh-keygen`). Check the whole chain with:

```sh
python3 tandem_mcp.py --verify
```

The ledger stores a SHA-256 hash of the prompt and of the answer, not their text, along with the folder, project, model, token counts and any error text. Two limits to know:

- The prompt hash is not guaranteed to equal a hash of your prompt alone. It usually covers the prompt with the project brief and any wrapper the tool adds, a system prompt passed to `ask_ollama`, `ask_grok` or `ask_open` is not included in it, and `delegate_edit` hashes the task without its wrapper.
- When a call fails, the error text can quote up to a few hundred characters of what the agent replied.

The ledger also names your folders and projects, so it is ignored by git and should stay that way.

The ledger's latest state is also noted in `~/.tandem/anchor.json` (`TANDEM_ANCHOR`), so a swapped or truncated ledger is caught. Point `TANDEM_ANCHOR` at another folder if that note should not live in the home directory. Copy the current anchor first, or the next `--verify` fails. Keeping the anchor off the ledger's folder still catches a swapped ledger; keeping it on another disk as well catches a swapped disk. If `tandem.local.json` is present but unreadable, Tandem stops instead of falling back to the home-folder anchor. If `TANDEM_SCRATCH` is set and `TANDEM_ANCHOR` is not, Tandem also stops, so a missing or misspelled anchor key cannot send that note back to the home folder. When scratch is set, the anchor path must be absolute. If the ledger already has lines and that anchor file is missing, Tandem refuses the call instead of writing a new anchor. One consequence: two clones under the same home folder share that anchor, and once both have made calls, `--verify` fails in each. Give each clone its own `TANDEM_ANCHOR`, or set `TANDEM_LEDGER_DIR`, which keeps the anchor inside that folder.

## Safety limits

- Cloud agents are called read-only. They can read files and answer. They cannot edit, run commands or send anything. The one exception is `delegate_edit`, where the other agent may write, and only inside its own worktree.
- An agent that was itself called through tandem cannot call another cloud agent, so two agents cannot loop on each other.
- Tandem keeps no daily count of calls unless you set one. Changed 2026-12-31: before, every cloud seat stopped at 40 calls a day, which refused calls while the plan behind the seat still had room. A seat now stops at the real limit of what is already paid for:
  - **Antigravity:** its own allowance, which tandem reads before each call. At zero the call is refused. If the allowance cannot be read, the call goes ahead and Antigravity decides.
  - **Claude Code:** the plan it is signed in to. Tandem cannot see that plan. If paid extra usage is switched on for the account, set `TANDEM_DAILY_CALLS_CLAUDE`.
  - **Grok:** the prepaid credit behind the xAI key. Every call is paid per token. If automatic top-up is switched on in the xAI console, nothing stops the spending, so set `TANDEM_DAILY_CALLS_GROK`. When the credit runs out, the error says so.
  - **The open seat:** the free tier's own refusal.
  - **Ollama:** local, no limit.
- A burst guard stops agents that loop on each other: no more than 30 calls to one seat inside 10 minutes (`TANDEM_BURST_CALLS`, `TANDEM_BURST_SECONDS`). It is counted from the ledger, failed calls included, and clears by itself. It is not a quota.
- You can still set a ceiling per day, for every cloud seat (`TANDEM_DAILY_CALLS`) or for one (`TANDEM_DAILY_CALLS_GROK` and so on). The seat's own setting wins. A ceiling that is set to something other than a whole number is not read as no ceiling: tandem says so on stderr and uses the shared ceiling, or 40.
- A call refused by the burst guard or a ceiling leaves no line in the ledger.
- The open seat sends its key only over https, or over plain http to this machine with no proxy in between. It refuses redirects, because a followed redirect would carry the key to an address nobody checked. It never sends a key that has a space, a line break or a non-ASCII character in it. If a provider echoes the key back, it is replaced with `<key>` in the answer, the error and the ledger line. These rules are the open seat's only: the Grok seat sends its key to `XAI_BASE_URL` as given.
- `delegate_edit` only works inside a git repository and only ever writes to a separate worktree.
- `local_search` skips files that look like secrets.

## Grok and long answers

Changed 2026-12-27. `grok-4.7` can think for four to five minutes before it writes a word. `ask_grok` used to wait once, for `TANDEM_TIMEOUT` seconds, and recorded those answers as `timed out`. Over HTTP it now streams the answer and works through these steps so that a reply comes back:

1. **Full thinking first.** Grok gets `TANDEM_GROK_THINK` seconds (360) to start writing.
2. **Lighter thinking if that is not enough.** The question is asked again with `reasoning_effort=low`, which answers in a fraction of the time. The answer ends with a note saying so. A model that rejects that setting is asked once more without it.
3. **Retries.** A dropped line, a busy server (429 or 5xx), an empty answer, or `TANDEM_GROK_IDLE` seconds (120) of silence is tried again, up to `TANDEM_GROK_RETRIES` more times (2) in a row.
4. **Partial answers are kept.** If the line drops or time runs out while Grok is writing, what arrived is returned with a note that it is incomplete.
5. **One overall limit.** All of it stays inside `TANDEM_GROK_TIMEOUT` seconds (900). A panel can therefore wait that long for the Grok seat.

A request xAI refuses, such as a bad key or an unknown model, fails at once. The ledger line for each answer records `attempts`, `reasoning_effort` and `cut`. `read_files=true` runs the Grok CLI instead and still uses `TANDEM_TIMEOUT`.

## The open seat

Added 2026-12-31. `ask_open` asks a free hosted open model, so a panel can hear from one more model family at no cost.

1. **Providers are tried in order.** NVIDIA, then Groq, then Cerebras. A provider is used only when its key is found: in the environment, in the Verified Work Record `.env`, in `~/.env`, or in the macOS Keychain items named in `TANDEM_<NAME>_KEYCHAIN`.
2. **Any failure moves on to the next provider.** A busy or silent provider is tried once more first. A refused request (bad key, unknown model) is not tried again on that provider, but the next provider is still asked, because its key and model are its own.
3. **Every provider that was asked is written down.** Each one that did not answer gets its own failed line in the ledger. Those lines are marked `fell_through` and do not count toward the burst guard or a daily ceiling, so one question counts once. If such a line cannot be written, no further provider is asked.
4. **The answer says who gave it.** It ends with a note naming the model and the provider, and any provider that failed first.
5. **It never reviews, debates or edits.** It cannot read files, so `review`, `plan_debate` and `delegate_edit` never use it.

It is not private. Free tiers may use what they are sent to improve their products, and every seat call carries a short project brief. For that reason `panel` leaves the open seat out unless you set `TANDEM_OPEN_PANEL=1`. Use `ask_ollama` for anything that must stay on the machine.

Pass `provider` to ask one provider only, with no fallback. Pass `model` to name a model for the first provider tried; a fallback provider always uses its own. Another OpenAI-style service can be added by name: list it in `TANDEM_OPEN_PROVIDERS`, set `TANDEM_OPEN_<NAME>_URL` (the address up to, with or without, `/v1`) and `TANDEM_OPEN_<NAME>_MODEL`, and put its key in `<NAME>_API_KEY`.

Free limits and model lists change without notice. If a default model is retired, set `TANDEM_OPEN_<NAME>_MODEL`.

## Settings

Set these in the environment, or in a `tandem.local.json` file beside the script (see `tandem.local.example.json`). The environment wins.

| Name | Default | Meaning |
|---|---|---|
| `TANDEM_DAILY_CALLS` | `0` (none) | A ceiling on calls per cloud seat per day. Unset or `0` means no ceiling |
| `TANDEM_DAILY_CALLS_<SEAT>` | (unset) | A ceiling per day for one seat: `AGY`, `CLAUDE`, `GROK` or `OPEN`. Wins over the one above, `0` included |
| `TANDEM_BURST_CALLS` | `30` | Most calls one cloud seat may get inside `TANDEM_BURST_SECONDS`. `0` switches the guard off |
| `TANDEM_BURST_SECONDS` | `600` | The length of that window, in seconds |
| `TANDEM_TIMEOUT` | `300` | Seconds to wait for one agent |
| `TANDEM_GROK_TIMEOUT` | `900` | Most seconds one `ask_grok` call over HTTP may take in all, every attempt included |
| `TANDEM_GROK_THINK` | `360` | Seconds of full thinking with no answer text before Grok is asked again with lighter thinking |
| `TANDEM_GROK_IDLE` | `120` | Seconds xAI may send nothing before an attempt is stopped as hung |
| `TANDEM_GROK_RETRIES` | `2` | Extra attempts after a dropped line, a hung attempt or a busy server |
| `TANDEM_OLLAMA_MODEL` | `qwen2.5:0.5b` | Local model for `ask_ollama` |
| `TANDEM_EMBED_MODEL` | `nomic-embed-text` | Local model for `local_search` |
| `TANDEM_GROK_MODEL` | `grok-4.7` | Model for `ask_grok` |
| `TANDEM_AGY_MODEL` | `gemini-4-hydrogen-medium` | Model for `ask_agy` |
| `TANDEM_AGY_COMMANDS` | (unset) | Shell commands your Antigravity settings already allow, comma separated. Tandem tells Antigravity it may use only these; any other command ends its run with no answer |
| `TANDEM_LEDGER_DIR` | `ledger/` beside the script | Where the ledger and keys live |
| `TANDEM_ANCHOR` | `~/.tandem/anchor.json`, or `anchor.json` inside `TANDEM_LEDGER_DIR` when that is set | Where the ledger's latest state is noted |
| `TANDEM_SCRATCH` | (unset) | A folder that must hold all temp files and worktrees. If set and missing, tandem stops instead of writing elsewhere. If set, `TANDEM_ANCHOR` must also be set |
| `TANDEM_WORKTREES` | `~/.tandem/tandem-worktrees`, or `tandem-worktrees` inside `TANDEM_SCRATCH` when that is set | Where `delegate_edit` puts its worktrees |
| `TANDEM_XAI_KEYCHAIN` | (unset) | macOS Keychain items to try for the xAI key, as `service:account`, comma separated |
| `TANDEM_OPEN_PANEL` | (unset) | Set to `1` to let `panel` ask the open seat too |
| `TANDEM_OPEN_PROVIDERS` | `nvidia,groq,cerebras` | The open seat's providers, in the order they are tried |
| `TANDEM_OPEN_<NAME>_MODEL` | NVIDIA `nvidia/nemotron-3-ultra-550b-a55b`, Groq `openai/gpt-oss-120b`, Cerebras `gpt-oss-120b` | Model for one provider, for example `TANDEM_OPEN_NVIDIA_MODEL` |
| `TANDEM_OPEN_<NAME>_URL` | each provider's own address | Another address for one provider, with or without a trailing `/v1` (tandem adds `/v1/chat/completions`). Must be https, or http on this machine |
| `TANDEM_<NAME>_KEYCHAIN` | (unset) | macOS Keychain items to try for one provider's key, for example `TANDEM_NVIDIA_KEYCHAIN`, as `service:account`, comma separated |
| `TANDEM_OPEN_TIMEOUT` | `300` | The time limit for one provider, in seconds, its retries included. A streamed answer is held to it; a provider that answers in one piece and sends it slowly can run past it |
| `TANDEM_OPEN_IDLE` | `120` | Seconds a provider may send nothing before an attempt is stopped as hung |
| `TANDEM_OPEN_RETRIES` | `1` | Extra attempts on one provider before the next is tried |
| `TANDEM_VWR_DIR` | `~/.vwr/app` | A Verified Work Record checkout (optional, below) |
| `TANDEM_VWR_CHANNEL` | `http://127.0.0.1:4400` | Verified Work Record's local recording channel |

## Verified Work Record

Tandem was built alongside [Verified Work Record](https://vwrec.com), a signed record of how AI was involved in a piece of work. The two fit together: when a Verified Work Record checkout is present, every tandem call is also filed under the right project in your work record, and local Ollama and Grok calls go through its recording channel so no turn goes unseen. Open-seat calls do not go through that channel yet: they are in tandem's signed ledger only. That is why every model tool takes a `cwd` (`local_search` takes a `path`).

Tandem works without it. If you want a public, checkable record of your AI-assisted work rather than a ledger that only lives on your machine, start at **[vwrec.com](https://vwrec.com)**.

## Adding another model

A new seat is not picked up from one place yet. In `tandem_mcp.py`:

1. Write an `ask_<name>` function that takes `args` and returns text, calls `check_daily_cap("<name>")` and calls `record()` with its own signer name.
2. Add it to `SEATS`, `NAMES` and, for a cloud model, `CLOUD_SEATS`.
3. Add its `ask_<name>` tool to the tool list and to `SELF_TOOL`, so the new host is not offered a tool that calls itself.
4. Add it to the fixed list in `panel_members()` so it joins `panel`, and to the tool names `check_daily_cap` counts.
5. Add it to the seats `ledger_ready()` makes keys for.
6. Register the server in the new client with `--host <name>` and give that client the rule in `clients/tandem-rule.md`.

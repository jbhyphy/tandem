# Changelog

## 2026/12/31

- Added: an open seat. `ask_open` asks a free hosted open model, trying NVIDIA, then Groq, then Cerebras, and using whichever has a key. Any OpenAI-style service can be added by name in the settings.
- Added: `panel` can ask the open seat too, once `TANDEM_OPEN_PANEL=1` is set. It is off by default because free tiers may use what they are sent.
- Added: every provider that is asked and does not answer gets its own failed line in the ledger. One question still counts once toward the daily ceiling.
- Added: the open seat sends its key only over https or to this machine, refuses redirects, never sends a malformed key, and replaces an echoed key with `<key>` in the answer, the error and the ledger line. The Grok seat is as it was.
- Changed: the Grok and open-seat keys are now tested before a call, as the other seats' keys already were.
- Changed: the streamed reader and the key lookup written for Grok are shared with the open seat. Grok's requests, retries and messages are the same.
- Not done: open-seat calls are not sent through Verified Work Record's recording channel. They are in tandem's signed ledger only.

Later the same day:

- Changed: no daily count of calls unless you set one. The shared ceiling of 40 calls per seat per day is gone; a seat stops at the real limit of what is already paid for. `TANDEM_DAILY_CALLS` now defaults to none, and `TANDEM_DAILY_CALLS_<SEAT>` sets a ceiling for one seat.
- Added: a burst guard, 30 calls to one seat inside 10 minutes, so agents that loop on each other are still stopped.
- Added: when xAI refuses a call because the prepaid credit is used up, the error says so. This wording has not been seen against a really empty account.
- Fixed: the session brief no longer loads the MCP server, so a missing scratch disk or a malformed timeout setting cannot stop it. The project lookup moved to `vwr_lookup.py`.
- Fixed: the session brief exits 1 with one line on stderr on any unexpected error, so a hook's fallback runs. Before, a traceback could leave a session with no brief and no reminder.
- Fixed: the session brief no longer crashes on a `workspacePaths` that is not a list, or in a folder that has been deleted, and no longer briefs another folder when the client's own folder is missing.
- Fixed: `session_brief.py grok` (a bare word) and `--host ""` are refused with exit 2. Before, they printed Claude's brief with exit 0.
- Fixed: a long now-file, or long profile text, is cut above the leads and the seat line, so they always stay in the brief.
- Fixed: a malformed Verified Work Record project list no longer raises, and a project whose folder is the root (`/` however written, a link to it, or `-` in the encoded form) no longer claims every folder.
- Changed: a number setting that cannot be read no longer stops the server. It is said once on stderr. A mistyped ceiling is never read as no ceiling: `TANDEM_DAILY_CALLS` falls back to 40, a seat's own ceiling falls back to the shared one (or 40 when there is none), and the burst settings fall back to 30 and 600.
- Changed: a call that tandem's own limits refuse leaves no ledger line, for every seat. Before, a refused Grok or open-seat call was written down as a failed call.
- Changed: `test_ledger_verify` checks the verifier against a ledger it makes itself, not this machine's ledger.

## 2026/12/27

- Changed: when the user asks for a review (code, project, business or plan), every seat now calls `review` as part of it, after its own pass and before answering. Rule text, session-start line, `review` tool description and the OpenCode fallback all say so.
- Fixed: a request for a code review no longer falls through the tiers. Before, `review` was only named for work that ships and as a last step, so sessions skipped it.
- Unchanged: simple questions, small edits, lookups and same-thread follow-ups still skip tandem.

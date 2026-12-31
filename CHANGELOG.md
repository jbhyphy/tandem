# Changelog

## 2026/12/31

- Added: an open seat. `ask_open` asks a free hosted open model, trying NVIDIA, then Groq, then Cerebras, and using whichever has a key. Any OpenAI-style service can be added by name in the settings.
- Added: `panel` can ask the open seat too, once `TANDEM_OPEN_PANEL=1` is set. It is off by default because free tiers may use what they are sent.
- Added: every provider that is asked and does not answer gets its own failed line in the ledger. One question still counts once toward the daily ceiling.
- Added: the open seat sends its key only over https or to this machine, refuses redirects, never sends a malformed key, and replaces an echoed key with `<key>` in the answer, the error and the ledger line. The Grok seat is as it was.
- Changed: the Grok and open-seat keys are now tested before a call, as the other seats' keys already were.
- Changed: the streamed reader and the key lookup written for Grok are shared with the open seat. Grok's requests, retries and messages are the same.
- Not done: open-seat calls are not sent through Verified Work Record's recording channel. They are in tandem's signed ledger only.

## 2026/12/27

- Changed: when the user asks for a review (code, project, business or plan), every seat now calls `review` as part of it, after its own pass and before answering. Rule text, session-start line, `review` tool description and the OpenCode fallback all say so.
- Fixed: a request for a code review no longer falls through the tiers. Before, `review` was only named for work that ships and as a last step, so sessions skipped it.
- Unchanged: simple questions, small edits, lookups and same-thread follow-ups still skip tandem.

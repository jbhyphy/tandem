# Changelog

## 2026/12/27

- Changed: when the user asks for a review (code, project, business or plan), every seat now calls `review` as part of it, after its own pass and before answering. Rule text, session-start line, `review` tool description and the OpenCode fallback all say so.
- Fixed: a request for a code review no longer falls through the tiers. Before, `review` was only named for work that ships and as a last step, so sessions skipped it.
- Unchanged: simple questions, small edits, lookups and same-thread follow-ups still skip tandem.

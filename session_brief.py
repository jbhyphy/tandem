#!/usr/bin/env python3
"""Print the project brief for the current folder, plus the tiered Tandem reminder.

Claude SessionStart wants plain text.
Grok SessionStart wants a JSON systemMessage:
    python3 session_brief.py --grok
Antigravity SessionStart wants injectSteps JSON and sends cwd on stdin:
    python3 session_brief.py --agy
Codex SessionStart accepts plain text and sends cwd on stdin:
    python3 session_brief.py --codex
Gemini CLI SessionStart wants additionalContext JSON:
    python3 session_brief.py --gemini
Other clients can print a plain brief for a named host:
    python3 session_brief.py --host opencode
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import project_brief  # noqa: E402

TIERED = (
    "Tandem is tiered: call panel for big decisions, plans, stuck work and security; "
    "review anything that ships, and call review as part of any review the user asks for; skip simple questions, small edits and lookups. Always pass cwd."
)

FLAG_HOSTS = {
    "--grok": "grok",
    "--agy": "agy",
    "--codex": "codex",
    "--gemini": "gemini",
    "--opencode": "opencode",
    "--cursor": "cursor",
    "--cli": "cli",
}


def _folder_from_stdin():
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        return os.getcwd()
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and os.path.isdir(cwd):
        return cwd
    paths = payload.get("workspacePaths") or []
    if paths and isinstance(paths[0], str) and os.path.isdir(paths[0]):
        return paths[0]
    return os.getcwd()


def brief_text(host, cwd):
    # Import after argv is parsed. tandem_mcp reads --host from sys.argv at import.
    saved = sys.argv[:]
    sys.argv = [saved[0]]
    try:
        import tandem_mcp  # noqa: E402
    finally:
        sys.argv = saved
    slug = tandem_mcp.vwr_project(cwd) if os.path.isdir(cwd) else None
    return project_brief.render(cwd, slug, host=host, vwr_dir=tandem_mcp.VWR_DIR).rstrip()


def _selected_host():
    args = sys.argv[1:]
    chosen = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in FLAG_HOSTS:
            chosen.append(FLAG_HOSTS[arg])
        elif arg == "--host":
            if i + 1 >= len(args) or args[i + 1].startswith("-"):
                sys.stderr.write("session_brief.py: --host needs a name\n")
                sys.exit(2)
            chosen.append(args[i + 1])
            i += 1
        elif arg.startswith("--host="):
            name = arg.split("=", 1)[1]
            if not name or name.startswith("-"):
                sys.stderr.write("session_brief.py: --host needs a name\n")
                sys.exit(2)
            chosen.append(name)
        elif arg.startswith("-"):
            sys.stderr.write(f"session_brief.py: unknown flag {arg}\n")
            sys.exit(2)
        i += 1
    if len(chosen) > 1:
        sys.stderr.write("session_brief.py: use one host flag\n")
        sys.exit(2)
    # Claude's SessionStart hook calls this script with no flag.
    return chosen[0] if chosen else "claude"


def main():
    host = _selected_host()
    reads_stdin = host in ("agy", "codex", "gemini")
    cwd = _folder_from_stdin() if reads_stdin else os.getcwd()
    text = brief_text(host, cwd) + "\n\n" + TIERED
    if host == "grok":
        sys.stdout.write(json.dumps({"systemMessage": text}) + "\n")
    elif host == "agy":
        sys.stdout.write(json.dumps({
            "injectSteps": [{"systemMessage": {"systemMessage": text}}]
        }) + "\n")
    elif host == "gemini":
        sys.stdout.write(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": text,
            }
        }) + "\n")
    else:
        sys.stdout.write(text + "\n")


if __name__ == "__main__":
    main()

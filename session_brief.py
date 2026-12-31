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

Exit codes: 0 with a brief, 2 for a wrong command line, 1 for anything else that went wrong
(the reason goes to stderr), so a hook's fallback always has something to act on.

Changed 2026-12-31: this script no longer loads the MCP server to find the project. The server's
start-up checks (scratch disk present, numeric timeout settings) used to stop the brief as well.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
sys.path.insert(0, HERE)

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


def _here():
    """The folder this process runs in. A folder that has since been removed (a deleted worktree)
    has no name any more: the home folder stands in for it."""
    try:
        return os.getcwd()
    except OSError:
        return HOME


def _folder_from_stdin():
    """The folder the client says the session is in. A path the client gives is used as given,
    even when it is not there (an unmounted disk): the brief then says no project claims it,
    which is true, and never describes some other folder in its place."""
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        return _here()
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and os.path.isabs(cwd):
        return cwd
    paths = payload.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str) and os.path.isabs(paths[0]):
        return paths[0]
    return _here()


def brief_text(host, cwd):
    import project_brief
    import vwr_lookup
    vwr_dir = vwr_lookup.local_vwr_dir(HERE, HOME)
    slug = vwr_lookup.vwr_project(cwd, vwr_dir, HOME) if os.path.isdir(cwd) else None
    return project_brief.render(cwd, slug, host=host, vwr_dir=vwr_dir).rstrip()


def _selected_host():
    args = sys.argv[1:]
    chosen = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in FLAG_HOSTS:
            chosen.append(FLAG_HOSTS[arg])
        elif arg == "--host":
            if i + 1 >= len(args) or not args[i + 1].strip() or args[i + 1].startswith("-"):
                sys.stderr.write("session_brief.py: --host needs a name\n")
                sys.exit(2)
            chosen.append(args[i + 1])
            i += 1
        elif arg.startswith("--host="):
            name = arg.split("=", 1)[1]
            if not name.strip() or name.startswith("-"):
                sys.stderr.write("session_brief.py: --host needs a name\n")
                sys.exit(2)
            chosen.append(name)
        elif arg.startswith("-"):
            sys.stderr.write(f"session_brief.py: unknown flag {arg}\n")
            sys.exit(2)
        else:
            # a bare word (say `grok` for `--grok`) used to be ignored, and the caller got Claude's
            # plain-text brief with exit 0, so its fallback never ran
            sys.stderr.write(f"session_brief.py: unexpected argument {arg!r} (did you mean --host {arg}?)\n")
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
    cwd = _folder_from_stdin() if reads_stdin else _here()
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


def run():
    """main(), with every unexpected failure turned into exit 1 and one line on stderr. A caller
    that only watches the exit code (Claude's wrapper, a hook's `||`) then still falls back."""
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        sys.stderr.write(f"session_brief.py: no brief ({e.__class__.__name__}: {e})\n")
        sys.exit(1)


if __name__ == "__main__":
    run()

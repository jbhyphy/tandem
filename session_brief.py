#!/usr/bin/env python3
"""Print the project brief for the current folder, plus the tiered Tandem reminder.

Claude SessionStart wants plain text. Grok SessionStart wants a JSON systemMessage:
    python3 session_brief.py --grok
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import project_brief  # noqa: E402
import tandem_mcp  # noqa: E402

TIERED = (
    "Tandem is tiered: call panel for big decisions, plans, stuck work and security; "
    "review anything that ships; skip small edits and lookups. Always pass cwd."
)


def brief_text(host):
    cwd = os.getcwd()
    slug = tandem_mcp.vwr_project(cwd) if os.path.isdir(cwd) else None
    return project_brief.render(cwd, slug, host=host, vwr_dir=tandem_mcp.VWR_DIR).rstrip()


def main():
    grok = "--grok" in sys.argv
    host = "grok" if grok else ("agy" if "--agy" in sys.argv else "claude")
    text = brief_text(host) + "\n\n" + TIERED
    if grok:
        sys.stdout.write(json.dumps({"systemMessage": text}) + "\n")
    else:
        sys.stdout.write(text + "\n")


if __name__ == "__main__":
    main()

import json
import os
import subprocess
import sys
from pathlib import Path

TANDEM = str(Path(__file__).with_name("tandem_mcp.py"))


def _mcp_tools(host: str) -> list[str]:
    payload = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        + "\n"
    )
    r = subprocess.run([sys.executable, TANDEM, "--host", host], input=payload, capture_output=True, text=True, check=True)
    lines = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
    return [t["name"] for t in lines[1]["result"]["tools"]]


def test_tools_list_excludes_self_per_host():
    agy = _mcp_tools("agy")
    assert "ask_agy" not in agy
    assert {"ask_claude", "ask_grok", "ask_ollama", "review", "panel", "plan_debate", "delegate_edit", "local_search"} <= set(agy)

    claude = _mcp_tools("claude")
    assert "ask_claude" not in claude
    assert {"ask_agy", "ask_grok", "ask_ollama"} <= set(claude)

    grok = _mcp_tools("grok")
    assert "ask_grok" not in grok
    assert {"ask_agy", "ask_claude", "ask_ollama"} <= set(grok)


def test_ledger_verify():
    r = subprocess.run([sys.executable, TANDEM, "--verify"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "LEDGER OK" in r.stdout

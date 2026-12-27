import json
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


BRIEF = str(Path(__file__).with_name("session_brief.py"))
ASK_ALL = {"ask_claude", "ask_agy", "ask_grok", "ask_ollama"}
EXTRAS = {"review", "panel", "plan_debate", "delegate_edit", "local_search"}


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


def test_new_hosts_offer_every_seat():
    for host in ("codex", "gemini", "opencode", "cursor", "cli"):
        tools = set(_mcp_tools(host))
        assert ASK_ALL <= tools, host
        assert EXTRAS <= tools, host


def test_host_equals_form_is_not_claude():
    tools = _mcp_tools_argv(["--host=codex"])
    assert "ask_claude" in tools
    assert ASK_ALL <= set(tools)


def test_host_flag_requires_a_name():
    for argv in (["--host"], ["--host="], ["--host", "--verify"]):
        r = subprocess.run([sys.executable, TANDEM, *argv], capture_output=True, text=True)
        assert r.returncode == 2, argv
        assert "needs a name" in r.stderr


def test_session_brief_hosts():
    claude = subprocess.run([sys.executable, BRIEF], capture_output=True, text=True, check=True)
    assert "This seat (Claude)" in claude.stdout

    for args in (
        ["--codex"],
        ["--opencode"],
        ["--cursor"],
        ["--cli"],
        ["--host", "codex"],
        ["--host=gemini"],
    ):
        r = subprocess.run(
            [sys.executable, BRIEF, *args],
            input="",
            capture_output=True,
            text=True,
            check=True,
        )
        assert "Leads:" in r.stdout, args
        assert "This seat (" not in r.stdout, args

    gemini = subprocess.run(
        [sys.executable, BRIEF, "--gemini"],
        input='{"cwd": "%s"}' % Path(__file__).parent,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(gemini.stdout)
    assert "additionalContext" in payload["hookSpecificOutput"]
    assert "Leads:" in payload["hookSpecificOutput"]["additionalContext"]

    missing = subprocess.run([sys.executable, BRIEF, "--host"], capture_output=True, text=True)
    assert missing.returncode == 2
    unknown = subprocess.run([sys.executable, BRIEF, "--host=codex", "--codex"], capture_output=True, text=True)
    assert unknown.returncode == 2


def test_unreadable_local_settings_exit_2(tmp_path):
    script = tmp_path / "tandem_mcp.py"
    script.write_text(Path(TANDEM).read_text())
    (tmp_path / "project_brief.py").write_text(Path(TANDEM).with_name("project_brief.py").read_text())
    (tmp_path / "tandem.local.json").write_text("{not json")
    r = subprocess.run([sys.executable, str(script), "--host", "grok"], capture_output=True, text=True)
    assert r.returncode == 2
    assert "could not be read" in r.stderr


def test_scratch_without_anchor_exit_2(tmp_path):
    script = tmp_path / "tandem_mcp.py"
    script.write_text(Path(TANDEM).read_text())
    (tmp_path / "project_brief.py").write_text(Path(TANDEM).with_name("project_brief.py").read_text())
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (tmp_path / "tandem.local.json").write_text(json.dumps({"TANDEM_SCRATCH": str(scratch)}))
    r = subprocess.run([sys.executable, str(script), "--host", "grok"], capture_output=True, text=True)
    assert r.returncode == 2
    assert "TANDEM_SCRATCH is set but TANDEM_ANCHOR is not" in r.stderr


def test_relative_anchor_exit_2(tmp_path):
    script = tmp_path / "tandem_mcp.py"
    script.write_text(Path(TANDEM).read_text())
    (tmp_path / "project_brief.py").write_text(Path(TANDEM).with_name("project_brief.py").read_text())
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (tmp_path / "tandem.local.json").write_text(json.dumps({
        "TANDEM_SCRATCH": str(scratch),
        "TANDEM_ANCHOR": "anchor.json",
    }))
    r = subprocess.run([sys.executable, str(script), "--host", "grok"], capture_output=True, text=True)
    assert r.returncode == 2
    assert "absolute path" in r.stderr


def test_ledger_verify():
    r = subprocess.run([sys.executable, TANDEM, "--verify"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "LEDGER OK" in r.stdout


def _mcp_tools_argv(extra):
    payload = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        + "\n"
    )
    r = subprocess.run([sys.executable, TANDEM, *extra], input=payload, capture_output=True, text=True, check=True)
    lines = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
    return [t["name"] for t in lines[1]["result"]["tools"]]


# ───────── Grok streaming: slow thinking is not a dead connection ─────────

def _load_tandem(monkeypatch):
    import importlib.util
    monkeypatch.setattr(sys, "argv", ["tandem_mcp.py", "--host", "claude"])
    spec = importlib.util.spec_from_file_location("tandem_under_test", TANDEM)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fake_xai(script):
    """A local stand-in for xAI. `script` is a list of (seconds to wait, bytes to send)."""
    import http.server
    import threading
    import time

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.server.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", self.server.ctype)
            self.end_headers()
            try:
                for wait, chunk in script:
                    time.sleep(wait)
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except OSError:
                pass

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.bodies, srv.ctype = [], "text/event-stream"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _sse(obj):
    return b"data: " + json.dumps(obj).encode() + b"\n\n"


def _thinking():
    return _sse({"model": "grok-test", "choices": [{"delta": {"reasoning_content": "hmm"}}]})


def test_grok_stream_outlasts_the_idle_limit(monkeypatch):
    # 2 seconds of thinking in 0.25 s steps, with a 1 s idle limit: the old single wait would have given up
    t = _load_tandem(monkeypatch)
    script = [(0.25, _thinking())] * 8 + [
        (0.1, _sse({"model": "grok-test", "choices": [{"delta": {"content": "Hello "}}]})),
        (0.1, _sse({"model": "grok-test", "choices": [{"delta": {"content": "there"}}]})),
        (0.0, _sse({"model": "grok-test", "choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 2}})),
        (0.0, b"data: [DONE]\n\n"),
    ]
    srv, base = _fake_xai(script)
    try:
        data = t.xai_chat(base, {"model": "grok-test", "messages": []}, "k", total=30, idle=1)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "Hello there"
    assert data["model"] == "grok-test"
    assert data["usage"] == {"prompt_tokens": 7, "completion_tokens": 2}
    assert srv.bodies[0]["stream"] is True
    assert srv.bodies[0]["stream_options"] == {"include_usage": True}


def test_grok_stream_fails_fast_when_silent(monkeypatch):
    import time
    import pytest
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai([(0.1, _thinking()), (20, b"data: [DONE]\n\n")])
    t0 = time.time()
    try:
        with pytest.raises(RuntimeError, match="sent nothing for 1 seconds"):
            t.xai_chat(base, {"model": "grok-test", "messages": []}, "k", total=30, idle=1)
    finally:
        srv.shutdown()
    assert time.time() - t0 < 5


def test_grok_stream_has_an_overall_limit(monkeypatch):
    import time
    import pytest
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai([(0.25, _thinking())] * 60)
    t0 = time.time()
    try:
        with pytest.raises(RuntimeError, match="did not finish within 2 seconds"):
            t.xai_chat(base, {"model": "grok-test", "messages": []}, "k", total=2, idle=1)
    finally:
        srv.shutdown()
    assert time.time() - t0 < 6


def test_grok_plain_json_answer_still_reads(monkeypatch):
    # an upstream that ignores stream=true and answers in one piece
    t = _load_tandem(monkeypatch)
    whole = {"model": "grok-test", "choices": [{"message": {"content": "one piece"}}], "usage": {"prompt_tokens": 1}}
    srv, base = _fake_xai([(0.0, json.dumps(whole).encode())])
    srv.ctype = "application/json"
    try:
        data = t.xai_chat(base, {"model": "grok-test", "messages": []}, "k", total=30, idle=1)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "one piece"


def test_grok_stream_error_event_is_a_failure(monkeypatch):
    import pytest
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai([(0.0, _sse({"error": {"message": "model overloaded"}}))])
    try:
        with pytest.raises(RuntimeError, match="model overloaded"):
            t.xai_chat(base, {"model": "grok-test", "messages": []}, "k", total=30, idle=1)
    finally:
        srv.shutdown()

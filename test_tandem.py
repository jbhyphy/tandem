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


# ───────── Grok: retries, lighter-thinking fallback, partial answers ─────────

def _fake_xai_seq(replies):
    """A stand-in for xAI that gives a different reply to each request in turn.
    Each reply is (status, script); script is a list of (seconds to wait, bytes to send)."""
    import http.server
    import threading
    import time

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.server.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            reply = replies[min(len(self.server.bodies), len(replies)) - 1]
            status, script = reply[0], reply[1]
            ctype = reply[2] if len(reply) > 2 else ("text/event-stream" if status == 200 else "application/json")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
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
    srv.bodies = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _answer(text="fine"):
    return [(0.0, _sse({"model": "grok-test", "choices": [{"delta": {"content": text}}]})),
            (0.0, _sse({"model": "grok-test", "choices": [{"delta": {}, "finish_reason": "stop"}]})),
            (0.0, b"data: [DONE]\n\n")]


_ASK = {"model": "grok-test", "messages": []}
_NO_SLEEP = lambda s: None  # noqa: E731


def test_grok_falls_back_to_lighter_thinking(monkeypatch):
    # full thinking runs past the thinking limit, so the question is asked again with low effort
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(200, [(0.25, _thinking())] * 40), (200, _answer("light answer"))])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=1, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "light answer"
    assert data["effort"] == "low" and data["attempts"] == 2
    assert "reasoning_effort" not in srv.bodies[0]
    assert srv.bodies[1]["reasoning_effort"] == "low"


def test_grok_retries_a_busy_server(monkeypatch):
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(503, [(0.0, b'{"error":"overloaded"}')]), (200, _answer())])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=10, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "fine"
    assert data["attempts"] == 2 and data["effort"] is None


def test_grok_retries_a_dropped_stream(monkeypatch):
    # the line closes while Grok is still thinking: nothing was written, so ask again
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(200, [(0.0, _thinking())]), (200, _answer())])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=10, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "fine" and data["attempts"] == 2


def test_grok_does_not_retry_a_refused_request(monkeypatch):
    import pytest
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(401, [(0.0, b'{"error":"bad key"}')]), (200, _answer())])
    try:
        with pytest.raises(RuntimeError, match="xAI error 401"):
            t.grok_answer(base, _ASK, "k", total=30, idle=2, think=10, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert len(srv.bodies) == 1


def test_grok_gives_up_after_its_retries(monkeypatch):
    import pytest
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(503, [(0.0, b'{"error":"overloaded"}')])])
    try:
        with pytest.raises(RuntimeError, match="3 times in a row"):
            t.grok_answer(base, _ASK, "k", total=30, idle=2, think=10, retries=2, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert len(srv.bodies) == 3


def test_grok_keeps_a_partial_answer(monkeypatch):
    # the answer was being written when the overall limit passed: return what there is, marked as cut
    t = _load_tandem(monkeypatch)
    piece = _sse({"model": "grok-test", "choices": [{"delta": {"content": "word "}}]})
    srv, base = _fake_xai_seq([(200, [(0.25, piece)] * 40)])
    try:
        data = t.grok_answer(base, _ASK, "k", total=2, idle=1, think=1, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"].startswith("word word")
    assert "cut off" in data["cut"]
    assert len(srv.bodies) == 1


def test_grok_model_without_effort_setting(monkeypatch):
    # a model that rejects reasoning_effort is asked once more without it, with no thinking limit
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([
        (200, [(0.25, _thinking())] * 40),
        (400, [(0.0, b'{"error":"This model does not support `reasoning_effort`"}')]),
        (200, [(0.25, _thinking())] * 6 + _answer("slow but whole")),
    ])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=1, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "slow but whole"
    assert data["effort"] is None and "reasoning_effort" not in srv.bodies[2]


def test_grok_retries_a_blank_answer(monkeypatch):
    # only whitespace came back: that is not an answer, so ask again
    t = _load_tandem(monkeypatch)
    blank = [(0.0, _sse({"model": "grok-test", "choices": [{"delta": {"content": "\n "}}]})), (0.0, b"data: [DONE]\n\n")]
    srv, base = _fake_xai_seq([(200, blank), (200, _answer())])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=10, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"].strip() == "fine" and data["attempts"] == 2


def test_grok_blank_text_does_not_stop_the_fallback(monkeypatch):
    # a stray newline early on must not count as "the answer has started"
    t = _load_tandem(monkeypatch)
    nl = _sse({"model": "grok-test", "choices": [{"delta": {"content": "\n"}}]})
    srv, base = _fake_xai_seq([(200, [(0.0, nl)] + [(0.25, _thinking())] * 40), (200, _answer("light answer"))])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=1, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "light answer" and data["effort"] == "low"


def test_grok_retries_an_empty_one_piece_reply(monkeypatch):
    t = _load_tandem(monkeypatch)
    whole = json.dumps({"model": "grok-test", "choices": [{"message": {"content": "one piece"}}]}).encode()
    srv, base = _fake_xai_seq([
        (200, [(0.0, b"")], "application/json"),
        (200, [(0.0, b'{"model": "grok-te')], "application/json"),
        (200, [(0.0, whole)], "application/json"),
    ])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=10, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "one piece" and data["attempts"] == 3


def test_grok_tls_drop_is_retried_and_keeps_text(monkeypatch):
    import ssl
    t = _load_tandem(monkeypatch)

    class Dropping:
        """A reply whose line breaks, the way a TLS connection closed without notice does."""
        headers = {"Content-Type": "text/event-stream"}

        def __init__(self, lines):
            self.lines = lines

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            for line in self.lines:
                yield line
            raise ssl.SSLEOFError("EOF occurred in violation of protocol")

    text = _sse({"model": "grok-test", "choices": [{"delta": {"content": "half an answer"}}]})
    monkeypatch.setattr(t.urllib.request, "urlopen", lambda *a, **k: Dropping([_thinking()]))
    import pytest
    with pytest.raises(t.GrokTransient):
        t.xai_chat("http://x", _ASK, "k", total=30, idle=2)
    monkeypatch.setattr(t.urllib.request, "urlopen", lambda *a, **k: Dropping([text]))
    data = t.xai_chat("http://x", _ASK, "k", total=30, idle=2)
    assert data["choices"][0]["message"]["content"] == "half an answer" and "cut off" in data["cut"]


def test_grok_overall_limit_holds_on_a_stalled_line(monkeypatch):
    # the idle wait must shrink as the overall limit nears, so a stall cannot run past it
    import time
    import pytest
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(200, [(0.4, _thinking())] * 4 + [(30, b"data: [DONE]\n\n")])])
    t0 = time.time()
    try:
        with pytest.raises(RuntimeError):
            t.grok_answer(base, _ASK, "k", total=3, idle=10, think=20, retries=0, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert time.time() - t0 < 5

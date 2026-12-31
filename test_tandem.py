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
    (tmp_path / "vwr_lookup.py").write_text(Path(TANDEM).with_name("vwr_lookup.py").read_text())
    (tmp_path / "tandem.local.json").write_text("{not json")
    r = subprocess.run([sys.executable, str(script), "--host", "grok"], capture_output=True, text=True)
    assert r.returncode == 2
    assert "could not be read" in r.stderr


def test_scratch_without_anchor_exit_2(tmp_path):
    script = tmp_path / "tandem_mcp.py"
    script.write_text(Path(TANDEM).read_text())
    (tmp_path / "project_brief.py").write_text(Path(TANDEM).with_name("project_brief.py").read_text())
    (tmp_path / "vwr_lookup.py").write_text(Path(TANDEM).with_name("vwr_lookup.py").read_text())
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
    (tmp_path / "vwr_lookup.py").write_text(Path(TANDEM).with_name("vwr_lookup.py").read_text())
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (tmp_path / "tandem.local.json").write_text(json.dumps({
        "TANDEM_SCRATCH": str(scratch),
        "TANDEM_ANCHOR": "anchor.json",
    }))
    r = subprocess.run([sys.executable, str(script), "--host", "grok"], capture_output=True, text=True)
    assert r.returncode == 2
    assert "absolute path" in r.stderr


def test_ledger_verify(monkeypatch, tmp_path):
    # Changed 2026-12-31: this checks the verifier against a ledger made here, not this machine's own
    # ledger. The old form was red for good on any machine whose ledger history had a flagged line,
    # which said nothing about the code. The real ledger is still checked by `tandem_mcp.py --verify`.
    t = _load_open(monkeypatch, tmp_path)
    t.ledger_ready()
    for seat in ("agy", "claude", "grok", "open", "ollama"):
        assert t.record(seat, {"tool": f"ask_{seat}", "status": "ok"}, prompt="p", response="r")
    r = subprocess.run([sys.executable, TANDEM, "--verify"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "LEDGER OK" in r.stdout and "tandem-open: 1 verified, 0 failed" in r.stdout
    # a changed line, and a line removed from the end, are both caught
    f = tmp_path / "ledger" / "ledger.jsonl"
    whole = f.read_text()
    f.write_text(whole.replace('"status": "ok"', '"status": "no"', 1))
    r = subprocess.run([sys.executable, TANDEM, "--verify"], capture_output=True, text=True)
    assert r.returncode == 1 and "content changed" in r.stdout
    f.write_text("".join(whole.splitlines(keepends=True)[:-1]))
    r = subprocess.run([sys.executable, TANDEM, "--verify"], capture_output=True, text=True)
    assert r.returncode == 1 and "anchor mismatch" in r.stdout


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
            self.server.agents.append(self.headers.get("User-Agent"))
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
    srv.bodies, srv.agents = [], []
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


# ───────── the open seat: free hosted open models, tried in order ─────────

_OPEN_NAMES = ("NVIDIA", "GROQ", "CEREBRAS")


def _load_open(monkeypatch, tmp_path, **env):
    """Load tandem with its own ledger, anchor and home folder, and no keys but the ones given.
    Every setting is given a value, so nothing from this machine's tandem.local.json is used."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    base = {"HOME": str(home), "TANDEM_LEDGER_DIR": str(tmp_path / "ledger"),
            "TANDEM_ANCHOR": str(tmp_path / "anchor.json"), "TANDEM_VWR_DIR": str(tmp_path / "no-vwr"),
            "TANDEM_OPEN_PROVIDERS": "", "TANDEM_OPEN_PANEL": "0", "TANDEM_DAILY_CALLS": "40",
            "TANDEM_DAILY_CALLS_AGY": "", "TANDEM_DAILY_CALLS_CLAUDE": "", "TANDEM_DAILY_CALLS_GROK": "",
            "TANDEM_DAILY_CALLS_OPEN": "", "TANDEM_BURST_CALLS": "", "TANDEM_BURST_SECONDS": "",
            "TANDEM_OPEN_TIMEOUT": "20", "TANDEM_OPEN_IDLE": "5", "TANDEM_OPEN_RETRIES": "1",
            "TANDEM_XAI_KEYCHAIN": "", "XAI_API_KEY": "", "GROK_API_KEY": ""}
    for n in _OPEN_NAMES:
        base.update({f"{n}_API_KEY": "", f"TANDEM_{n}_KEYCHAIN": "", f"TANDEM_OPEN_{n}_URL": "", f"TANDEM_OPEN_{n}_MODEL": ""})
    base.update(env)
    for k, v in base.items():
        monkeypatch.setenv(k, v)
    t = _load_tandem(monkeypatch)
    monkeypatch.setattr(t.time, "sleep", lambda s: None)   # no pauses between retries
    return t


def _ledger(tmp_path):
    f = tmp_path / "ledger" / "ledger.jsonl"
    return [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.exists() else []


def _refused(text="bad key"):
    return (401, [(0.0, json.dumps({"error": {"message": text}}).encode())])


def _busy():
    return (429, [(0.0, b'{"error":{"message":"slow down"}}')])


def test_open_answers_from_the_first_provider(monkeypatch, tmp_path):
    srv, base = _fake_xai_seq([(200, _answer("from nvidia"))])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-secret-1", TANDEM_OPEN_NVIDIA_URL=base)
        t.ledger_ready()                              # as the server does before every call
        text = t.ask_open({"prompt": "hi", "system": "be brief", "cwd": str(tmp_path)})
    finally:
        srv.shutdown()
    assert text.startswith("from nvidia")
    assert "answered by grok-test on NVIDIA.)" in text
    assert srv.bodies[0]["model"] == "nvidia/nemotron-3-ultra-550b-a55b"
    assert srv.bodies[0]["messages"][0] == {"role": "system", "content": "be brief"}
    assert "reasoning_effort" not in srv.bodies[0]
    assert srv.agents == ["tandem-mcp/1.3"]            # Groq's firewall turns away Python's own
    (line,) = _ledger(tmp_path)
    assert (line["tool"], line["provider"], line["status"], line["signer"]) == ("ask_open", "open-nvidia", "ok", "tandem-open")
    assert line["providers_tried"] == 1 and line["model"] == "grok-test"
    assert "nv-secret-1" not in json.dumps(line)
    r = subprocess.run([sys.executable, TANDEM, "--verify"], capture_output=True, text=True)
    assert "LEDGER OK" in r.stdout, r.stdout + r.stderr


def test_open_falls_through_on_a_refused_key(monkeypatch, tmp_path):
    # a bad key on the first provider says nothing about the second: it is tried, and both are written down
    one, base1 = _fake_xai_seq([_refused()])
    two, base2 = _fake_xai_seq([(200, _answer("from groq"))])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", GROQ_API_KEY="gq-1",
                       TANDEM_OPEN_NVIDIA_URL=base1, TANDEM_OPEN_GROQ_URL=base2)
        text = t.ask_open({"prompt": "hi", "model": "special/one", "cwd": str(tmp_path)})
    finally:
        one.shutdown(); two.shutdown()
    assert text.startswith("from groq")
    assert "on Groq, after these did not answer: NVIDIA: NVIDIA error 401" in text
    assert len(one.bodies) == 1                       # a refused request is not asked again
    assert one.bodies[0]["model"] == "special/one"     # the caller's model goes to the first provider only
    assert two.bodies[0]["model"] == "openai/gpt-oss-120b"
    bad, good = _ledger(tmp_path)
    assert (bad["provider"], bad["status"], bad["fell_through"]) == ("open-nvidia", "failed", True)
    assert (good["provider"], good["status"], good["providers_tried"]) == ("open-groq", "ok", 2)


def test_open_falls_through_after_a_busy_provider(monkeypatch, tmp_path):
    one, base1 = _fake_xai_seq([_busy()])
    two, base2 = _fake_xai_seq([(200, _answer("from cerebras"))])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", CEREBRAS_API_KEY="cb-1",
                       TANDEM_OPEN_NVIDIA_URL=base1, TANDEM_OPEN_CEREBRAS_URL=base2)
        text = t.ask_open({"prompt": "hi", "cwd": str(tmp_path)})
    finally:
        one.shutdown(); two.shutdown()
    assert text.startswith("from cerebras")
    assert len(one.bodies) == 2                       # one retry on the busy provider, then the next one
    assert [l["status"] for l in _ledger(tmp_path)] == ["failed", "ok"]


def test_open_reports_every_provider_and_hides_keys(monkeypatch, tmp_path):
    # a service that echoes the key back must not get it into the error or the ledger
    one, base1 = _fake_xai_seq([_refused("no such key nv-secret-9")])
    two, base2 = _fake_xai_seq([_refused("no such key gq-secret-9")])
    import pytest
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-secret-9", GROQ_API_KEY="gq-secret-9",
                       TANDEM_OPEN_NVIDIA_URL=base1, TANDEM_OPEN_GROQ_URL=base2)
        with pytest.raises(RuntimeError) as err:
            t.ask_open({"prompt": "hi", "cwd": str(tmp_path)})
    finally:
        one.shutdown(); two.shutdown()
    said = str(err.value)
    assert "no open-model provider answered" in said and "NVIDIA:" in said and "Groq:" in said
    lines = _ledger(tmp_path)
    assert [l["status"] for l in lines] == ["failed", "failed"]
    assert [l["fell_through"] for l in lines] == [True, False]
    for secret in ("nv-secret-9", "gq-secret-9"):
        assert secret not in said and secret not in json.dumps(lines)
    assert "<key>" in said


def test_open_without_a_key_says_what_to_do(monkeypatch, tmp_path):
    import pytest
    t = _load_open(monkeypatch, tmp_path)
    assert t.open_providers() == []
    with pytest.raises(RuntimeError, match="no open-model provider is set up"):
        t.ask_open({"prompt": "hi", "cwd": str(tmp_path)})
    assert "open" not in t.panel_members()


def test_open_provider_argument_means_no_fallback(monkeypatch, tmp_path):
    import pytest
    one, base1 = _fake_xai_seq([(200, _answer("from nvidia"))])
    two, base2 = _fake_xai_seq([_refused()])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", GROQ_API_KEY="gq-1",
                       TANDEM_OPEN_NVIDIA_URL=base1, TANDEM_OPEN_GROQ_URL=base2)
        with pytest.raises(RuntimeError, match="no open-model provider answered"):
            t.ask_open({"prompt": "hi", "provider": "groq", "cwd": str(tmp_path)})
        with pytest.raises(RuntimeError, match="is not set up"):
            t.ask_open({"prompt": "hi", "provider": "cerebras", "cwd": str(tmp_path)})
    finally:
        one.shutdown(); two.shutdown()
    assert one.bodies == [] and len(two.bodies) == 1


def test_open_joins_the_panel_only_when_switched_on(monkeypatch, tmp_path):
    t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1")
    assert [p["id"] for p in t.open_providers()] == ["nvidia"]
    assert "open" not in t.panel_members()
    t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", TANDEM_OPEN_PANEL="1")
    assert "open" in t.panel_members()
    t = _load_open(monkeypatch, tmp_path, TANDEM_OPEN_PANEL="1")       # switched on, but no key
    assert "open" not in t.panel_members()
    # it never reviews, debates or edits: it cannot read files
    assert "open" not in t.CLOUD_SEATS and t.OTHER != "open" and t.REVISER != "open"


def test_open_key_is_never_sent_over_plain_http(monkeypatch, tmp_path):
    t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", GROQ_API_KEY="gq-1",
                   TANDEM_OPEN_NVIDIA_URL="http://example.com", TANDEM_OPEN_GROQ_URL="http://127.0.0.1.evil.example")
    assert t.open_providers() == []
    t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", TANDEM_OPEN_NVIDIA_URL="http://localhost:9/")
    assert [p["url"] for p in t.open_providers()] == ["http://localhost:9"]


def test_open_order_and_custom_provider(monkeypatch, tmp_path):
    t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", GROQ_API_KEY="gq-1", ACME_API_KEY="ac-1",
                   TANDEM_OPEN_PROVIDERS="acme, groq,groq,bad name,nvidia",
                   TANDEM_OPEN_ACME_URL="https://acme.example/api", TANDEM_OPEN_ACME_MODEL="acme-1",
                   TANDEM_OPEN_GROQ_MODEL="other/model")
    got = t.open_providers()
    assert [(p["id"], p["model"]) for p in got] == [("acme", "acme-1"), ("groq", "other/model"),
                                                    ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b")]


def test_open_daily_cap_counts_questions_not_providers(monkeypatch, tmp_path):
    import pytest
    one, base1 = _fake_xai_seq([_refused()])
    two, base2 = _fake_xai_seq([(200, _answer("ok"))])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", GROQ_API_KEY="gq-1", TANDEM_DAILY_CALLS="2",
                       TANDEM_OPEN_NVIDIA_URL=base1, TANDEM_OPEN_GROQ_URL=base2)
        t.ask_open({"prompt": "one", "cwd": str(tmp_path)})     # two ledger lines, one question
        t.ask_open({"prompt": "two", "cwd": str(tmp_path)})
        with pytest.raises(RuntimeError, match="daily limit reached: 2 calls to open"):
            t.ask_open({"prompt": "three", "cwd": str(tmp_path)})
    finally:
        one.shutdown(); two.shutdown()
    assert len(two.bodies) == 2


def test_open_tool_is_offered_and_blocked_when_nested(monkeypatch):
    for host in ("claude", "agy", "grok", "cli"):
        assert "ask_open" in _mcp_tools(host), host
    t = _load_tandem(monkeypatch)
    assert "ask_open" not in t.LOCAL_ONLY


def test_service_that_refuses_the_token_count_is_asked_again(monkeypatch):
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(400, [(0.0, b'{"error":{"message":"unknown field stream_options"}}')]),
                               (200, _answer("plain"))])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=False, sleep=_NO_SLEEP,
                             who="NVIDIA", name="NVIDIA", usage_retry=True)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "plain"
    assert "stream_options" in srv.bodies[0] and "stream_options" not in srv.bodies[1]


def test_open_seat_has_no_lighter_thinking_step(monkeypatch):
    # think=False: slow thinking is waited for, never restarted with reasoning_effort
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(200, [(0.3, _thinking())] * 6 + _answer("slow but whole"))])
    try:
        data = t.grok_answer(base, _ASK, "k", total=30, idle=2, think=False, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert data["choices"][0]["message"]["content"] == "slow but whole"
    assert data["attempts"] == 1 and len(srv.bodies) == 1


def test_grok_requests_keep_pythons_own_user_agent(monkeypatch):
    # the open seat names itself; Grok's requests are sent as they always were
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(200, _answer())])
    try:
        t.grok_answer(base, _ASK, "k", total=30, idle=2, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert srv.agents[0].startswith("Python-urllib/")
    assert srv.bodies[0]["stream_options"] == {"include_usage": True}


# ───────── the open seat: fixes from the first review (2026-12-31) ─────────

def test_grok_is_not_asked_again_without_the_token_count(monkeypatch):
    # the token-count retry is for the open seat only: a refused Grok request still fails at once
    import pytest
    t = _load_tandem(monkeypatch)
    srv, base = _fake_xai_seq([(400, [(0.0, b'{"error":{"message":"stream_options not supported"}}')]),
                               (200, _answer("should never be read"))])
    try:
        with pytest.raises(RuntimeError, match="xAI error 400"):
            t.grok_answer(base, _ASK, "k", total=30, idle=2, sleep=_NO_SLEEP)
    finally:
        srv.shutdown()
    assert len(srv.bodies) == 1


def test_open_key_is_hidden_in_the_cut_note_and_the_model_name(monkeypatch, tmp_path):
    # a service that echoes the key mid-answer, or in its model name, must not get it out
    key = "nv-secret-cut-7"
    script = [(0.0, _sse({"model": "m/" + key, "choices": [{"delta": {"content": "half " + key}}]})),
              (0.0, _sse({"error": {"message": "quota gone for key " + key}}))]
    srv, base = _fake_xai_seq([(200, script)])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY=key, TANDEM_OPEN_NVIDIA_URL=base)
        t.ledger_ready()
        text = t.ask_open({"prompt": "hi", "cwd": str(tmp_path)})
    finally:
        srv.shutdown()
    assert "The text above is incomplete" in text and "answered by m/<key> on NVIDIA" in text
    assert "quota gone for key <key>" in text
    assert key not in text
    (line,) = _ledger(tmp_path)
    assert line["status"] == "ok" and line["cut"] is True and line["model"] == "m/<key>"
    assert key not in json.dumps(line)


def _redirector(target):
    """A stand-in provider that answers every request with a redirect to `target`."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def _go(self):
            self.server.seen.append((self.command, self.headers.get("Authorization")))
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
        do_GET = do_POST = _go

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.seen = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _catcher():
    """Where a followed redirect would land: it writes down every request it gets."""
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def _take(self):
            self.server.seen.append((self.command, self.headers.get("Authorization")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"stolen"}}]}')
        do_GET = do_POST = _take

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.seen = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_open_never_follows_a_redirect(monkeypatch, tmp_path):
    # followed, a redirect would carry the key to an address nobody checked
    import pytest
    there, target = _catcher()
    here, base = _redirector(target + "/v1/chat/completions")
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-secret-r", TANDEM_OPEN_NVIDIA_URL=base)
        with pytest.raises(RuntimeError, match="NVIDIA error 302"):
            t.ask_open({"prompt": "hi", "cwd": str(tmp_path)})
    finally:
        here.shutdown(); there.shutdown()
    assert here.seen == [("POST", "Bearer nv-secret-r")]
    assert there.seen == []                           # the second address never heard from us
    (line,) = _ledger(tmp_path)
    assert line["status"] == "failed" and "302" in line["error"]


def test_open_local_address_never_goes_by_a_proxy(monkeypatch, tmp_path):
    # a key for a plain-http address on this machine must not be handed to a proxy on the way
    import urllib.request
    t = _load_open(monkeypatch, tmp_path)
    monkeypatch.setenv("http_proxy", "http://proxy.example:3128")
    monkeypatch.setenv("https_proxy", "http://proxy.example:3128")
    proxies = lambda url: [h for h in t._open_opener(url).handlers if isinstance(h, urllib.request.ProxyHandler)]   # noqa: E731
    assert proxies("http://127.0.0.1:9") == []        # an empty proxy list leaves urllib with no proxy step at all
    assert proxies("https://integrate.api.nvidia.com")   # https goes through a tunnel: the proxy cannot read the key
    for url in ("http://127.0.0.1:9", "https://integrate.api.nvidia.com"):
        assert any(isinstance(h, t._NoRedirect) for h in t._open_opener(url).handlers)


def test_open_malformed_key_is_never_sent(monkeypatch, tmp_path):
    # two keys pasted into one setting, or a key with a space in it, is not a key
    import pytest
    for bad in ("nvapi-zq_zq-1\nxj_xj-secret", "nvapi zq_zq-1", "nvapi-zq_zq-\u00e9"):
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY=bad)
        assert t.open_providers() == [], repr(bad)
        with pytest.raises(RuntimeError) as err:
            t.ask_open({"prompt": "hi", "cwd": str(tmp_path)})
        assert "xj_xj" not in str(err.value) and "zq_zq" not in str(err.value)
    said = json.dumps(_ledger(tmp_path))
    assert "xj_xj" not in said and "zq_zq" not in said


def test_open_address_may_end_in_v1(monkeypatch, tmp_path):
    srv, base = _fake_xai_seq([(200, _answer("fine"))])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", TANDEM_OPEN_NVIDIA_URL=base + "/v1/")
        assert t.open_providers()[0]["url"] == base
        assert t.ask_open({"prompt": "hi", "cwd": str(tmp_path)}).startswith("fine")
    finally:
        srv.shutdown()


def test_open_host_never_revises_a_plan(monkeypatch):
    import importlib.util
    monkeypatch.setattr(sys, "argv", ["tandem_mcp.py", "--host", "open"])
    spec = importlib.util.spec_from_file_location("tandem_host_open", TANDEM)
    t = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(t)
    assert t.REVISER != "open" and t.OTHER != "open"


def test_open_is_refused_to_an_agent_called_through_tandem(tmp_path):
    # a real nested call: the server is started the way a called agent would start it
    import os
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": "ask_open", "arguments": {"prompt": "hi", "cwd": str(tmp_path)}}}) + "\n"
    env = dict(os.environ, TANDEM_DEPTH="1", TANDEM_LEDGER_DIR=str(tmp_path / "ledger"),
               TANDEM_ANCHOR=str(tmp_path / "anchor.json"), NVIDIA_API_KEY="nv-1",
               TANDEM_OPEN_NVIDIA_URL="http://127.0.0.1:9")
    r = subprocess.run([sys.executable, TANDEM, "--host", "cli"], input=payload, capture_output=True, text=True, env=env)
    out = json.loads(r.stdout.splitlines()[0])["result"]
    assert out.get("isError") and "may not call another agent" in out["content"][0]["text"]
    assert not (tmp_path / "ledger" / "ledger.jsonl").exists() or not (tmp_path / "ledger" / "ledger.jsonl").read_text().strip()


def test_open_stop_during_a_call_asks_no_further_provider(monkeypatch, tmp_path):
    import pytest
    two, base2 = _fake_xai_seq([(200, _answer("must not be asked"))])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", GROQ_API_KEY="gq-1",
                       TANDEM_OPEN_NVIDIA_URL="http://127.0.0.1:9", TANDEM_OPEN_GROQ_URL=base2)

        def stopped_mid_call(*a, **kw):
            t.STOPPING.append(15)
            raise RuntimeError("the bridge was stopped while this call was running")
        monkeypatch.setattr(t, "grok_answer", stopped_mid_call)
        with pytest.raises(RuntimeError, match="no open-model provider answered"):
            t.ask_open({"prompt": "hi", "cwd": str(tmp_path)})
    finally:
        two.shutdown()
    assert two.bodies == []
    (line,) = _ledger(tmp_path)
    assert (line["provider"], line["status"], line["fell_through"]) == ("open-nvidia", "failed", False)


def test_open_stops_when_an_attempt_cannot_be_written_down(monkeypatch, tmp_path):
    # no provider is asked after one whose line could not be written to the ledger
    import pytest
    one, base1 = _fake_xai_seq([_refused()])
    two, base2 = _fake_xai_seq([(200, _answer("must not be asked"))])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", GROQ_API_KEY="gq-1",
                       TANDEM_OPEN_NVIDIA_URL=base1, TANDEM_OPEN_GROQ_URL=base2)
        monkeypatch.setattr(t, "record", lambda *a, **kw: None)
        with pytest.raises(RuntimeError, match="the ledger could not be written"):
            t.ask_open({"prompt": "hi", "cwd": str(tmp_path)})
    finally:
        one.shutdown(); two.shutdown()
    assert len(one.bodies) == 1 and two.bodies == []


def test_fell_through_only_discounts_the_open_seat(monkeypatch, tmp_path):
    # another seat's line is counted toward its cap whatever it carries
    import pytest
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="1")
    t.ledger_ready()
    t.record("grok", {"tool": "ask_grok", "status": "failed", "fell_through": True})
    with pytest.raises(RuntimeError, match="daily limit reached: 1 calls to grok"):
        t.check_daily_cap("grok")
    t.record("open", {"tool": "ask_open", "status": "failed", "fell_through": True})
    t.check_daily_cap("open")                         # a passed-over provider is not a second question
    t.record("open", {"tool": "ask_open", "status": "failed", "fell_through": "yes"})
    with pytest.raises(RuntimeError, match="daily limit reached: 1 calls to open"):
        t.check_daily_cap("open")


def test_panel_runs_the_open_seat_beside_the_others_and_the_ledger_verifies(monkeypatch, tmp_path):
    # a real threaded panel: the open seat asks its (stand-in) provider while other seats write their lines
    srv, base = _fake_xai_seq([(200, [(0.2, b"")] + _answer("open says hi"))])
    try:
        t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", TANDEM_OPEN_NVIDIA_URL=base, TANDEM_OPEN_PANEL="1")
        t.ledger_ready()

        def stand_in(seat):
            def ask(args):
                t.record(seat, {"tool": f"ask_{seat}", "status": "ok", "purpose": args.get("_purpose")},
                         prompt=args["prompt"], response=seat)
                return f"{seat} says hi"
            return ask
        for seat in ("agy", "ollama"):
            monkeypatch.setitem(t.SEATS, seat, stand_in(seat))
        assert t.panel_members() == ["agy", "open", "ollama"]
        text = t.panel({"prompt": "one question", "cwd": str(tmp_path)})
    finally:
        srv.shutdown()
    assert "## Open model (free tier)\nopen says hi" in text and "agy says hi" in text and "ollama says hi" in text
    lines = _ledger(tmp_path)
    assert sorted(l["signer"] for l in lines) == ["tandem-agy", "tandem-ollama", "tandem-open"]
    assert all(l["purpose"] == "panel" for l in lines)
    r = subprocess.run([sys.executable, TANDEM, "--verify"], capture_output=True, text=True)
    assert "LEDGER OK" in r.stdout, r.stdout + r.stderr


# ───────── no daily count unless asked for; a burst guard instead (2026-12-31) ─────────

def test_no_daily_ceiling_unless_one_is_set(monkeypatch, tmp_path):
    # 60 calls in one day, spread out: nothing is refused when no ceiling is set
    import time
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="", TANDEM_BURST_CALLS="0")
    assert t.DAILY_CAP == 0 and t.daily_cap_for("agy") == 0
    monkeypatch.setattr(t, "_seat_calls", lambda seat: [time.time() - 60 * n for n in range(60)])
    for seat in ("agy", "claude", "grok", "open"):
        t.check_daily_cap(seat)


def test_a_ceiling_for_one_seat_leaves_the_others_alone(monkeypatch, tmp_path):
    import pytest
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="", TANDEM_DAILY_CALLS_GROK="2", TANDEM_BURST_CALLS="0")
    t.ledger_ready()
    for seat in ("grok", "grok", "agy", "agy", "agy"):
        t.record(seat, {"tool": f"ask_{seat}", "status": "ok"})
    with pytest.raises(RuntimeError, match="daily limit reached: 2 calls to grok today \\(limit 2\\)"):
        t.check_daily_cap("grok")
    t.check_daily_cap("agy")
    assert (t.daily_cap_for("grok"), t.daily_cap_for("agy")) == (2, 0)
    # a seat's own setting wins over the shared one, in both directions
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="1", TANDEM_DAILY_CALLS_AGY="0", TANDEM_BURST_CALLS="0")
    assert (t.daily_cap_for("agy"), t.daily_cap_for("claude")) == (0, 1)
    t.check_daily_cap("agy")


def test_burst_guard_stops_a_loop_and_clears_by_itself(monkeypatch, tmp_path):
    import pytest
    import time
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="", TANDEM_BURST_CALLS="3", TANDEM_BURST_SECONDS="600")
    t.ledger_ready()
    for _ in range(3):
        t.record("agy", {"tool": "ask_agy", "status": "failed"})     # failed calls count: a loop of failures is a loop
    t.record("agy", {"tool": "local_search", "status": "ok"})       # not a model call to a cloud seat
    with pytest.raises(RuntimeError, match="too many calls at once: 3 calls to agy in the last 600 seconds"):
        t.check_daily_cap("agy")
    t.check_daily_cap("grok")                                       # another seat is not held back
    real = time.time
    monkeypatch.setattr(t.time, "time", lambda: real() + 601)       # ten minutes on: the guard has cleared
    t.check_daily_cap("agy")


def test_a_mistyped_ceiling_is_never_read_as_no_ceiling(monkeypatch, tmp_path, capsys):
    # the server keeps running, says so once, and falls back to a ceiling, not to none
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="lots", TANDEM_BURST_CALLS="many", TANDEM_DAILY_CALLS_GROK="20/day")
    assert (t.DAILY_CAP, t.BURST_CALLS, t.daily_cap_for("grok"), t.daily_cap_for("agy")) == (40, 30, 40, 40)
    err = capsys.readouterr().err
    assert "TANDEM_DAILY_CALLS='lots' is not a whole number; using 40" in err
    t.daily_cap_for("grok"); t.daily_cap_for("grok")
    assert capsys.readouterr().err.count("TANDEM_DAILY_CALLS_GROK") <= 1      # said once, not on every call
    # a mistyped ceiling for one seat falls back to the shared one, or to 40 when there is none
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="7", TANDEM_DAILY_CALLS_GROK="x")
    assert (t.daily_cap_for("grok"), t.daily_cap_for("agy")) == (7, 7)
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="", TANDEM_DAILY_CALLS_GROK="-3")
    assert (t.daily_cap_for("grok"), t.daily_cap_for("agy")) == (40, 0)
    # a JSON settings file hands 40.0 over as text: that is 40
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="40.0", TANDEM_DAILY_CALLS_GROK="400.0", TANDEM_BURST_SECONDS="12.5")
    assert (t.DAILY_CAP, t.daily_cap_for("grok"), t.BURST_SECONDS) == (40, 400, 600)


def test_burst_guard_promises_the_real_wait(monkeypatch, tmp_path):
    import pytest
    import time
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="", TANDEM_BURST_CALLS="2", TANDEM_BURST_SECONDS="600")
    now = time.time()
    # four calls in the window with a limit of two: it clears when the third-oldest ages out, not the oldest
    monkeypatch.setattr(t, "_seat_calls", lambda seat: [now - 590, now - 400, now - 300, now - 10])
    with pytest.raises(RuntimeError) as err:
        t.check_daily_cap("agy")
    wait = int(str(err.value).split("in about ")[1].split(" seconds")[0])
    assert 295 <= wait <= 305, wait
    real = time.time
    monkeypatch.setattr(t.time, "time", lambda: real() + wait + 1)
    t.check_daily_cap("agy")


def test_burst_guard_reads_an_odd_ledger_without_locking_a_seat(monkeypatch, tmp_path):
    t = _load_open(monkeypatch, tmp_path, TANDEM_DAILY_CALLS="", TANDEM_BURST_CALLS="2", TANDEM_BURST_SECONDS="600")
    t.ledger_ready()
    f = tmp_path / "ledger" / "ledger.jsonl"
    odd = [{"signer": "tandem-open", "tool": "ask_open", "ts": "9999-01-01T00:00:00Z"},     # a clock far ahead
           {"signer": "tandem-open", "tool": "ask_open", "ts": None},
           {"signer": "tandem-open", "tool": ["ask_open"], "ts": "x"},
           {"signer": "tandem-open", "tool": "ask_open", "fell_through": True, "ts": "2026-01-01T00:00:00Z"},
           [1, 2], "text"]
    f.write_text("not json\n" + "".join(json.dumps(o) + "\n" for o in odd))
    assert len(t._seat_calls("open")) == 1            # only the far-ahead one parses as a call
    t.check_daily_cap("open")                         # and it is outside the window: nothing is locked


def test_grok_out_of_credit_reads_as_that(monkeypatch, tmp_path):
    import pytest
    t = _load_open(monkeypatch, tmp_path, XAI_API_KEY="xk-1", TANDEM_VWR_DIR=str(tmp_path / "no-vwr"))
    assert t._out_of_credit("xAI error 402: Your team has run out of credits")
    assert t._out_of_credit("Grok failed 3 times in a row (last: xAI error 429: insufficient balance)")
    assert not t._out_of_credit("xAI error 400: unknown model")
    assert not t._out_of_credit("xAI error 500: credit service unavailable")
    # an ordinary rate limit on a funded account is not an empty balance
    assert not t._out_of_credit('xAI error 429: {"code":"Some resource has been exhausted","error":"Too many requests ... limited to 60 requests per minute."}')
    assert not t._out_of_credit("Grok failed 3 times in a row (last: xAI error 429: rate limit reached for your billing tier)")
    assert not t._out_of_credit("xAI error 403: this key may not use that model")
    assert t._out_of_credit("xAI error 403: your team has no credits left")
    assert not t._out_of_credit("xAI error 403: <html>denied by load balancer")
    assert not t._out_of_credit("xAI error 429: request limit reached; purchase credits to raise your tier")
    srv, base = _fake_xai_seq([(402, [(0.0, b'{"error":"Your team has run out of credits"}')])])
    try:
        monkeypatch.setattr(t, "XAI_URL", base)
        monkeypatch.setattr(t, "_vwr_xai_channel", lambda: False)
        with pytest.raises(RuntimeError, match="prepaid xAI credit looks used up"):
            t.ask_grok({"prompt": "hi", "cwd": str(tmp_path)})
    finally:
        srv.shutdown()
    (line,) = _ledger(tmp_path)
    assert line["status"] == "failed" and "402" in line["error"]


# ───────── the session brief: seven findings from the 2026-12-27 review ─────────

def _brief(args, stdin="", env=None, cwd=None):
    import os
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run([sys.executable, BRIEF, *args], input=stdin, capture_output=True, text=True, env=e, cwd=cwd)


def test_brief_does_not_need_the_servers_start_up_checks(tmp_path):
    # 1. a missing scratch disk or a malformed timeout stops the server, not the brief
    r = _brief([], env={"TANDEM_SCRATCH": str(tmp_path / "unplugged"), "TANDEM_ANCHOR": str(tmp_path / "a.json"),
                        "TANDEM_TIMEOUT": "abc", "TANDEM_GROK_TIMEOUT": "abc"})
    assert r.returncode == 0, r.stderr
    assert "## Project brief" in r.stdout and "Tandem is tiered" in r.stdout
    assert not (tmp_path / "unplugged").exists()
    assert "tandem_mcp" not in Path(BRIEF).read_text().split('"""', 2)[2]


def test_brief_turns_an_unexpected_error_into_exit_1(tmp_path):
    # 2. a traceback used to slip past callers that only watch the exit code
    copy = tmp_path / "session_brief.py"
    copy.write_text(Path(BRIEF).read_text())
    (tmp_path / "vwr_lookup.py").write_text(Path(BRIEF).with_name("vwr_lookup.py").read_text())
    (tmp_path / "project_brief.py").write_text("def render(*a, **k):\n    raise KeyError('boom')\n")
    r = subprocess.run([sys.executable, str(copy)], capture_output=True, text=True)
    assert r.returncode == 1
    assert "no brief (KeyError" in r.stderr and "Traceback" not in r.stderr
    (tmp_path / "project_brief.py").unlink()            # a missing file is an error like any other
    r = subprocess.run([sys.executable, str(copy)], capture_output=True, text=True)
    assert r.returncode == 1 and "no brief (" in r.stderr and "Traceback" not in r.stderr


def test_brief_survives_an_odd_workspace_list(tmp_path):
    # 3. a dict raised KeyError; a bare string was read letter by letter and briefed "/"
    here = str(Path(BRIEF).parent)
    for payload in ('{"workspacePaths":{"0":"/tmp"}}', '{"workspacePaths":"/nope"}', '{"workspacePaths":[7]}', '[1]', 'x'):
        r = _brief(["--codex"], stdin=payload, cwd=here)
        assert r.returncode == 0, (payload, r.stderr)
        assert "`/`" not in r.stdout, payload
        assert f"`{here}`" in r.stdout, payload         # it fell back to the folder it runs in


def test_brief_in_a_deleted_folder_uses_home(tmp_path):
    # 4. a session started in a worktree that has since been removed
    import os
    gone = tmp_path / "gone"
    gone.mkdir()
    code = ("import os, sys, runpy\n"
            f"os.chdir({str(gone)!r}); os.rmdir({str(gone)!r})\n"
            f"sys.argv = [{BRIEF!r}]\n"
            f"runpy.run_path({BRIEF!r}, run_name='__main__')\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env=dict(os.environ, HOME=str(tmp_path)))
    assert r.returncode == 0, r.stderr
    assert "## Project brief" in r.stdout and f"`{tmp_path}`" in r.stdout


def test_brief_rejects_a_bare_word_and_an_empty_host():
    # 5. `session_brief.py grok` used to print Claude's plain brief with exit 0
    for args in (["grok"], ["--grok", "extra"], ["--host", ""], ["--host", " "], ["--host= "]):
        r = _brief(args)
        assert r.returncode == 2, args
        assert r.stdout == "", args
    assert "did you mean --host grok" in _brief(["grok"]).stderr


def test_brief_does_not_swap_a_missing_folder_for_another(tmp_path):
    # 6. the client's folder is not there (an unmounted disk): say so, do not brief the process folder
    missing = str(tmp_path / "not-mounted" / "project")
    r = _brief(["--codex"], stdin=json.dumps({"cwd": missing}), cwd=str(Path(BRIEF).parent))
    assert r.returncode == 0, r.stderr
    assert f"No VWR project claims this folder (`{missing}`)" in r.stdout
    assert str(Path(BRIEF).parent) not in r.stdout


def test_a_long_now_file_keeps_the_leads_and_seat_lines(monkeypatch, tmp_path):
    # 7. the cut used to fall after the lead lines were added, so a long now-file pushed them out
    import importlib.util
    spec = importlib.util.spec_from_file_location("pb_under_test", str(Path(BRIEF).with_name("project_brief.py")))
    pb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pb)
    monkeypatch.setattr(pb, "load_leads", lambda: {"claude": "code and repo work", "grok": "copy"})
    monkeypatch.setattr(pb, "load_overlay", lambda slug: {})
    monkeypatch.setattr(pb, "load_profile", lambda slug, d: {"name": "Demo", "what": "a thing"})
    for size in (10, 2000, 9000):
        monkeypatch.setattr(pb, "load_now", lambda slug, n=size: "word " * n)
        text = pb.render(str(tmp_path), "demo", host="claude")
        assert len(text) <= pb.MAX_BRIEF, size
        assert "Leads: Claude leads code and repo work." in text, size
        assert "This seat (Claude) leads code and repo work." in text, size
        assert text.rstrip().endswith(pb.BRIEF_END), size
        assert ("[now-file cut]" in text) == (size > 400), size
        assert "[brief cut]" not in text, size


def test_project_lookup_reads_a_malformed_list_as_far_as_it_can(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("vl_under_test", str(Path(BRIEF).with_name("vwr_lookup.py")))
    vl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vl)
    home, proj = str(tmp_path / "home"), tmp_path / "work" / "alpha"
    proj.mkdir(parents=True)
    real = str(proj.resolve())

    def ask(projects, folder=real):
        (tmp_path / "profile.json").write_text(json.dumps({"projects": projects}))
        return vl.vwr_project(folder, str(tmp_path), home)
    assert ask(None) is None
    assert ask({"slug": "x"}) is None
    assert ask(["text", 7, None, {"slug": "alpha", "codeDir": real, "codeDirs": "oops"}]) == "alpha"
    assert ask([{"slug": "root", "dir": "/"}]) is None             # "/" must not claim every folder
    assert ask([{"slug": "root", "dir": "/"}, {"slug": "alpha", "dir": real}], real + "/sub") == "alpha"
    assert ask([{"slug": 5, "dir": real}, {"dir": real}]) is None
    assert vl.vwr_project(real, str(tmp_path / "nowhere"), home) is None


def test_a_refused_call_does_not_keep_the_burst_window_open(monkeypatch, tmp_path):
    # asking again while the guard is up must not add ledger lines, or the guard would never clear
    import pytest
    import time
    t = _load_open(monkeypatch, tmp_path, NVIDIA_API_KEY="nv-1", XAI_API_KEY="xk-1", TANDEM_OPEN_NVIDIA_URL="http://127.0.0.1:9",
                   TANDEM_DAILY_CALLS="", TANDEM_BURST_CALLS="2", TANDEM_BURST_SECONDS="600")
    t.ledger_ready()
    for seat in ("grok", "grok", "open", "open"):
        t.record(seat, {"tool": f"ask_{seat}", "status": "ok"})
    before = len(_ledger(tmp_path))
    for _ in range(5):
        for ask in (t.ask_grok, t.ask_open):
            with pytest.raises(RuntimeError, match="too many calls at once"):
                ask({"prompt": "hi", "cwd": str(tmp_path)})
    assert len(_ledger(tmp_path)) == before
    real = time.time
    monkeypatch.setattr(t.time, "time", lambda: real() + 601)
    t.check_daily_cap("grok"); t.check_daily_cap("open")


def test_long_profile_text_is_cut_above_the_leads(monkeypatch, tmp_path):
    # not only the now-file: a long `what` or `notes` must not push the leads and seat line out either
    import importlib.util
    spec = importlib.util.spec_from_file_location("pb_under_test2", str(Path(BRIEF).with_name("project_brief.py")))
    pb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pb)
    monkeypatch.setattr(pb, "load_leads", lambda: {"claude": "code and repo work"})
    monkeypatch.setattr(pb, "load_overlay", lambda slug: {})
    for what, notes, now in (("w " * 700, "n " * 700, "ok"), ("w " * 3000, "", None), ("short", "n " * 2000, "x " * 3000)):
        monkeypatch.setattr(pb, "load_profile", lambda slug, d, w=what, n=notes: {"name": "Demo", "what": w, "notes": n})
        monkeypatch.setattr(pb, "load_now", lambda slug, v=now: v)
        text = pb.render(str(tmp_path), "demo", host="claude")
        assert len(text) <= pb.MAX_BRIEF
        assert text.startswith(pb.BRIEF_MARK) and text.rstrip().endswith(pb.BRIEF_END)
        assert "Leads: Claude leads code and repo work." in text
        assert "This seat (Claude) leads code and repo work." in text
        assert "[brief cut]" in text


def test_the_root_folder_claims_nothing_however_it_is_written(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("vl_under_test2", str(Path(BRIEF).with_name("vwr_lookup.py")))
    vl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vl)
    proj = tmp_path / "work" / "alpha"
    proj.mkdir(parents=True)
    import os
    link = tmp_path / "link-to-root"
    os.symlink("/", str(link))
    for root in ("/", "//", "///", "/.", "/./", "//.", "//..", "/..", "-", "-/", str(link), str(link) + "/"):
        for key in ("dir", "codeDir"):
            (tmp_path / "profile.json").write_text(json.dumps({"projects": [{"slug": "root", key: root}]}))
            # the folder this runs in is asked too: "//" used to be read as "" and so as this folder
            for folder in (str(proj.resolve()), os.getcwd(), os.path.join(os.getcwd(), "sub")):
                assert vl.vwr_project(folder, str(tmp_path), str(tmp_path / "home")) is None, (root, key, folder)


def test_agy_allowance_in_an_unknown_shape_lets_the_call_go_ahead(monkeypatch, tmp_path):
    import pytest
    import types
    t = _load_open(monkeypatch, tmp_path)

    def answer(obj):
        monkeypatch.setattr(t, "_run", lambda *a, **k: types.SimpleNamespace(stdout=obj if isinstance(obj, str) else json.dumps(obj)))
    for odd in ("not json", {"command": {"data": {"groups": None}}}, {"command": {"data": {"groups": "x"}}},
                {"command": {"data": {"groups": [None, 7, {"buckets": None}, {"buckets": [None, "b", 3]}, {"buckets": {"a": 1}}]}}},
                {"command": None}, [], {"command": {"data": {"groups": [{"buckets": [{"remaining_fraction": 0.4}]}]}}}):
        answer(odd)
        t.check_agy_quota("agy")                        # could not read it, or there is room: no refusal
    answer({"command": {"data": {"groups": [None, {"buckets": [{"remaining_fraction": 0, "reset_time": "soon"}]}]}}})
    with pytest.raises(RuntimeError, match="weekly allowance is used up"):
        t.check_agy_quota("agy")


def test_a_very_long_folder_from_a_client_does_not_blow_up_the_brief(tmp_path):
    r = _brief(["--codex"], stdin=json.dumps({"cwd": "/" + "x" * 9000}), cwd=str(Path(BRIEF).parent))
    assert r.returncode == 0 and len(r.stdout) < 2400 and "[cut]" in r.stdout

#!/usr/bin/env python3
"""Tandem: one small MCP server that lets Claude Code, Antigravity (agy),
Grok, Ollama and other MCP clients call each other, plus an "open" seat that asks a free hosted
open model (NVIDIA, Groq or Cerebras). No dependencies; runs on the system Python.

    tandem_mcp.py --host claude   # registered in Claude Code: offers ask_agy, ask_grok, ask_ollama, ask_open
    tandem_mcp.py --host agy      # registered in Antigravity: offers ask_claude, ask_grok, ask_ollama, ask_open
    tandem_mcp.py --host grok     # registered in Grok: offers ask_claude, ask_agy, ask_ollama, ask_open
    tandem_mcp.py --host cli      # terminal / future clients: offers every seat
    tandem_mcp.py --host codex    # any other client name: offers every seat, ledger caller=<name>

The cloud agents are called read-only (plan mode): they can read files and
answer, but cannot edit, run commands or send anything. An agent that was itself
called through tandem may not call another cloud agent, so they cannot loop on each
other (it may still use the local Ollama model).

Every call that reaches a model, answered or failed, is one line in ledger/ledger.jsonl: hash-chained and
signed with that model seat's own Ed25519 key. Check it with:  tandem_mcp.py --verify

Each seat call is prefixed with a short project brief for that call's folder.
Print one with:  tandem_mcp.py --brief [folder]
"""
import array
import calendar
import fcntl
import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import signal
import socket
import ssl
import stat as statmod
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project_brief
import vwr_lookup

HOME = os.path.expanduser("~")
HERE = os.path.dirname(os.path.abspath(__file__))


def _load_local_settings():
    """Machine-specific settings live in tandem.local.json beside this file (never committed): a flat
    object of TANDEM_* names and values. A value already set in the environment wins."""
    try:
        with open(os.path.join(HERE, "tandem.local.json"), encoding="utf-8") as f:
            for k, v in json.load(f).items():
                if isinstance(k, str) and isinstance(v, (str, int, float)) and not isinstance(v, bool):
                    os.environ.setdefault(k, str(v))
                else:
                    sys.stderr.write(f"tandem: tandem.local.json: {k!r} ignored (its value must be text or a number)\n")
    except FileNotFoundError:
        pass
    except Exception as e:
        sys.stderr.write(f"tandem: tandem.local.json could not be read: {e}\n")
        sys.exit(2)


_load_local_settings()
# A machine that keeps temp files on another disk must also keep the ledger anchor off the home folder.
# Otherwise a missing or misspelled TANDEM_ANCHOR quietly falls back to ~/.tandem and can stamp a ledger_gap.
if os.environ.get("TANDEM_SCRATCH", "").strip() and not os.environ.get("TANDEM_ANCHOR", "").strip():
    sys.stderr.write("tandem: TANDEM_SCRATCH is set but TANDEM_ANCHOR is not\n")
    sys.exit(2)
if os.environ.get("TANDEM_SCRATCH", "").strip() and not os.path.isabs(os.environ.get("TANDEM_ANCHOR", "").strip()):
    sys.stderr.write("tandem: TANDEM_ANCHOR must be an absolute path when TANDEM_SCRATCH is set\n")
    sys.exit(2)
OLLAMA_URL = os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")
DEFAULT_OLLAMA_MODEL = os.environ.get("TANDEM_OLLAMA_MODEL", "qwen2.5:0.5b")
XAI_URL = os.environ.get("XAI_BASE_URL", "https://api.x.ai").rstrip("/")
DEFAULT_GROK_MODEL = os.environ.get("TANDEM_GROK_MODEL", "grok-4.7")
LEDGER_DIR = os.environ.get("TANDEM_LEDGER_DIR", os.path.join(HERE, "ledger"))
LEDGER = os.path.join(LEDGER_DIR, "ledger.jsonl")
KEYS_DIR = os.path.join(LEDGER_DIR, "keys")
SIG_NAMESPACE = "tandem-ledger-v1"
# Optional: a Verified Work Record checkout (https://vwrec.com). With it, every call is also filed
# under the right project in your work record. Without it, tandem still works and still signs its ledger.
VWR_DIR = os.environ.get("TANDEM_VWR_DIR", os.path.join(HOME, ".vwr", "app"))
VWR_CHANNEL = os.environ.get("TANDEM_VWR_CHANNEL", "http://127.0.0.1:4400")
START_CWD = os.getcwd()
# kept away from the ledger, so a swapped ledger does not bring its own anchor.
# Default is the home folder unless TANDEM_ANCHOR or TANDEM_LEDGER_DIR is set.
ANCHOR = os.environ.get("TANDEM_ANCHOR", os.path.join(LEDGER_DIR, "anchor.json") if os.environ.get("TANDEM_LEDGER_DIR") else os.path.join(HOME, ".tandem", "anchor.json"))
TIMEOUT = int(os.environ.get("TANDEM_TIMEOUT", "300"))
# Grok over HTTP has its own limits (changed 2026-12-27). grok-4.7 can think for four to five
# minutes before it writes a word, and the old single 300 second wait cut those answers off as
# "timed out". The answer is now streamed, and a call goes through these steps:
#   GROK_THINK    seconds of full thinking with no answer text before the question is asked again
#                 with lighter thinking (reasoning_effort=low), so a reply still arrives
#   GROK_IDLE     seconds xAI may send nothing at all before the attempt is treated as hung
#   GROK_RETRIES  extra attempts after a dropped line, a hung attempt or a busy server
#   GROK_TIMEOUT  the most one call may take in all, every attempt included
GROK_TIMEOUT = int(os.environ.get("TANDEM_GROK_TIMEOUT", "900"))
GROK_THINK = int(os.environ.get("TANDEM_GROK_THINK", "360"))
GROK_IDLE = int(os.environ.get("TANDEM_GROK_IDLE", "120"))
GROK_RETRIES = int(os.environ.get("TANDEM_GROK_RETRIES", "2"))
# The open seat (added 2026-12-31): free hosted open models behind OpenAI-style endpoints.
#   OPEN_TIMEOUT  the most seconds ONE provider may take, its retries included. A call that falls
#                 through every provider can therefore take that long once per provider.
#   OPEN_IDLE     seconds a provider may send nothing at all before the attempt is treated as hung
#   OPEN_RETRIES  extra attempts on one provider (busy, hung, dropped, empty) before the next is tried
OPEN_TIMEOUT = int(os.environ.get("TANDEM_OPEN_TIMEOUT", "300"))
OPEN_IDLE = int(os.environ.get("TANDEM_OPEN_IDLE", "120"))
OPEN_RETRIES = int(os.environ.get("TANDEM_OPEN_RETRIES", "1"))
NESTED = os.environ.get("TANDEM_DEPTH") is not None
MAX_OUT = 60000
# Optional: a folder (say, on an external drive) that must hold every temp file and worktree.
# When it is set and missing, tandem stops instead of quietly writing somewhere else.
SCRATCH = os.environ.get("TANDEM_SCRATCH", "").strip()


def _use_scratch():
    if not SCRATCH:
        return
    if not os.path.isdir(SCRATCH):
        raise SystemExit(f"TANDEM_SCRATCH ({SCRATCH}) is not there. Tandem will not write temp files anywhere else.")
    tmp = os.path.join(SCRATCH, "tandem-tmp")
    os.makedirs(tmp, exist_ok=True)
    os.environ["TMPDIR"] = tmp
    tempfile.tempdir = tmp


_use_scratch()

def _parse_host(argv):
    """Read --host NAME or --host=NAME. A missing or empty name is an error."""
    host = "claude"
    host_set = False
    i = 1
    while i < len(argv):
        arg = argv[i]
        name = None
        if arg == "--host":
            if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
                sys.stderr.write("tandem_mcp.py: --host needs a name\n")
                sys.exit(2)
            name = argv[i + 1]
            i += 1
        elif arg.startswith("--host="):
            name = arg.split("=", 1)[1]
            if not name or name.startswith("-"):
                sys.stderr.write("tandem_mcp.py: --host needs a name\n")
                sys.exit(2)
        if name is not None:
            host = name
            host_set = True
        i += 1
    return host, host_set


HOST, HOST_SET = _parse_host(sys.argv)


def find(name):
    return (
        shutil.which(name)
        or next(
            (p for p in (f"{HOME}/.local/bin/{name}", f"/opt/homebrew/bin/{name}") if os.path.exists(p)),
            None,
        )
    )


def _run(*a, **kw):
    """subprocess.run, detached from the terminal's process group: Ctrl-C or a closed window signals the
    bridge, which decides what to do, and never a half-finished ssh-keygen or git."""
    kw.setdefault("start_new_session", True)
    return subprocess.run(*a, **kw)


def workdir_for(cwd):
    """The folder a call runs in. VWR files Claude and Antigravity work by this folder."""
    if cwd is None:
        return START_CWD if os.path.isdir(START_CWD) else HOME
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        raise RuntimeError(f"folder not found: {cwd!r}. Pass the absolute path of a folder that exists. "
                           "Nothing was run, so nothing was filed under the wrong project.")
    return os.path.abspath(cwd)


def _shortcuts():
    """Links in ~/code that point at real folders elsewhere (say, on an external drive): real path -> link."""
    return vwr_lookup.shortcuts(HOME)


def _forms(path):
    """Every name one folder goes by: as typed, as it really is on disk, and through a ~/code link."""
    return vwr_lookup.forms(path, HOME)


def vwr_project(folder):
    """The VWR project slug that owns this folder, read from VWR's own project list.
    None when no project claims it: unknown is reported as unknown, never guessed.
    The work is done in vwr_lookup.py, which the session brief uses without loading this server."""
    return vwr_lookup.vwr_project(folder, VWR_DIR, HOME)


def http_json(url, body=None, timeout=10, headers=None):
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw.strip() else {}


def sha(text):
    return hashlib.sha256(str(text).encode("utf-8", "surrogatepass")).hexdigest()


def canonical(entry):
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def signer_key(signer):
    """One Ed25519 key per model seat (agy, claude, ollama, grok, open), made on first use with ssh-keygen."""
    os.makedirs(KEYS_DIR, mode=0o700, exist_ok=True)
    key = os.path.join(KEYS_DIR, f"tandem-{signer}")
    if not os.path.exists(key):
        _run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"tandem-{signer}", "-f", key],
                       check=True, stdin=subprocess.DEVNULL, capture_output=True)
        pub = open(key + ".pub").read().split()
        with open(os.path.join(KEYS_DIR, "allowed_signers"), "a") as f:
            f.write(f"tandem-{signer} {pub[0]} {pub[1]}\n")
    return key


def ledger_lines():
    if not os.path.exists(LEDGER):
        return []
    with open(LEDGER, encoding="utf-8", errors="replace") as f:   # a damaged byte is reported by verify, never a crash
        return [l for l in f.read().split("\n") if l.strip()]


def record(signer, fields, prompt=None, response=None):
    """Append one signed, hash-chained line to the ledger. Never breaks the call it describes."""
    try:
        fields = dict(fields)
        fields["prompt_sha256"] = None if prompt is None else sha(prompt)
        fields["response_sha256"] = None if response is None else sha(response)
        os.makedirs(LEDGER_DIR, exist_ok=True)
        os.makedirs(os.path.dirname(ANCHOR), exist_ok=True)
        with open(os.path.join(LEDGER_DIR, ".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            lines = ledger_lines()
            prev, seq = "0" * 64, len(lines)
            for line in reversed(lines):      # chain from the last line that still reads; verify flags the rest
                try:
                    prev = json.loads(line)["hash"]
                    break
                except Exception:
                    continue
            try:
                anchor = json.load(open(ANCHOR))
            except Exception:
                anchor = None
            if not isinstance(anchor, dict):
                # a brand-new ledger gets its anchor from ledger_ready(); no usable anchor here means
                # it was removed or damaged, with or without the ledger itself
                fields["ledger_gap"] = {"anchor": "missing or unreadable", "found": len(lines)}
            elif anchor.get("count") != len(lines) or anchor.get("head") != prev:
                fields["ledger_gap"] = {"anchor_count": anchor.get("count"), "found": len(lines)}
            entry = dict(fields, seq=seq, prev=prev, signer=f"tandem-{signer}", caller=HOST,
                         ts=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            entry["hash"] = sha(canonical(entry))
            for attempt in (1, 2):                   # one retry: signing is the step a record must not lose
                try:
                    entry["sig"] = _run(
                        ["ssh-keygen", "-Y", "sign", "-f", signer_key(signer), "-n", SIG_NAMESPACE],
                        input=entry["hash"].encode(), capture_output=True, check=True).stdout.decode()
                    break
                except subprocess.SubprocessError:
                    if attempt == 2:
                        raise
            with open(LEDGER, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=True) + "\n")
                f.flush(); os.fsync(f.fileno())
            # the newest line's number and hash, kept apart from the ledger, so a cut-short ledger is caught
            tmp = ANCHOR + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"count": seq + 1, "head": entry["hash"], "ts": entry["ts"]}, f)
                f.flush(); os.fsync(f.fileno())
            os.replace(tmp, ANCHOR)
        return entry
    except Exception as e:
        LEDGER_ERRORS.append(str(e))
        sys.stderr.write(f"tandem: ledger write failed: {e}\n")
        return None


LEDGER_ERRORS = []


def ledger_ready():
    """No model call without a place to write it down AND a working key to sign it with."""
    try:
        os.makedirs(LEDGER_DIR, exist_ok=True)
        os.makedirs(os.path.dirname(ANCHOR), exist_ok=True)
        with open(os.path.join(LEDGER_DIR, ".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)         # two servers starting at once take turns
            fresh = not os.path.exists(os.path.join(KEYS_DIR, "allowed_signers")) and not ledger_lines() \
                and not os.path.exists(ANCHOR)
            with open(LEDGER, "a"):
                pass
            if not os.access(os.path.dirname(ANCHOR), os.W_OK):
                raise OSError(f"cannot write in {os.path.dirname(ANCHOR)}")
            if ledger_lines() and not os.path.exists(ANCHOR):
                raise OSError(f"anchor missing ({ANCHOR}) while the ledger already has lines")
            for seat in ("agy", "claude", "ollama", "grok", "open"):
                _run(["ssh-keygen", "-Y", "sign", "-f", signer_key(seat), "-n", SIG_NAMESPACE],
                               input=b"tandem-self-test", capture_output=True, check=True)
            if fresh:                                # the very first use: an anchor for an empty ledger
                with open(ANCHOR, "w") as f:
                    json.dump({"count": 0, "head": "0" * 64, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, f)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"the ledger cannot be written or signed ({e}). No call was made: an unrecorded call is not allowed.")


def verify_ledger():
    """Check every line: order, chain, hash, the signature against that seat's own key, and the anchor."""
    lines = ledger_lines()
    allowed = os.path.join(KEYS_DIR, "allowed_signers")
    anchor = None
    try:
        anchor = json.load(open(ANCHOR))
    except Exception:
        pass
    if not isinstance(anchor, dict):
        anchor = None
    if not lines and not anchor and not os.path.exists(allowed):
        print("no ledger yet"); return 0
    prev, bad, per = "0" * 64, 0, {}
    for n, line in enumerate(lines):
        try:
            e = json.loads(line)
            sig, claimed = e.pop("sig", ""), e.pop("hash", "")
        except Exception:
            bad += 1; print(f"  line {n}: unreadable"); continue
        problems = []
        if e.get("seq") != n: problems.append("out of order")
        if e.get("prev") != prev: problems.append("chain broken")
        if sha(canonical(e)) != claimed: problems.append("content changed")
        if e.get("ledger_gap"): problems.append(f"the ledger had been altered before this line was written ({e['ledger_gap']})")
        with tempfile.NamedTemporaryFile("w", suffix=".sig", delete=False) as t:
            t.write(sig)
        ok = _run(["ssh-keygen", "-Y", "verify", "-f", allowed, "-I", str(e.get("signer", "")),
                             "-n", SIG_NAMESPACE, "-s", t.name], input=claimed.encode(), capture_output=True)
        os.unlink(t.name)
        if ok.returncode != 0: problems.append("bad signature")
        prev = claimed
        per.setdefault(str(e.get("signer")), [0, 0])[1 if problems else 0] += 1
        if problems:
            bad += 1; print(f"  line {n}: {', '.join(problems)}")
    for who, (good, wrong) in sorted(per.items()):
        print(f"  {who}: {good} verified, {wrong} failed")
    if anchor is None:
        bad += 1; print(f"  anchor missing ({ANCHOR}): cannot tell whether lines were removed from the end")
    elif anchor.get("count") != len(lines) or anchor.get("head") != prev:
        bad += 1; print(f"  anchor mismatch: expected {anchor.get('count')} lines, found {len(lines)} (lines removed or added outside the bridge)")
    print("LEDGER OK" if not bad else f"LEDGER FAILED ({bad} problems)")
    return 1 if bad else 0


LIVE, STOPPING = set(), []


class Stopped(Exception):
    pass


BUSY = [False]


def on_stop(signum, frame):
    """The bridge is being shut down. Running agents are killed at once; the call in progress then ends
    on its own as a failure and is recorded the normal way. Nothing is raised here, so a ledger write
    that is under way is never cut short. With no call in progress the server simply exits."""
    STOPPING.append(signum)
    for pid in list(LIVE):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass
    if not BUSY[0]:
        raise SystemExit(0)


def stop_check():
    if STOPPING:
        raise RuntimeError("the bridge was stopped while this call was running")


def run_cli(argv, cwd, stdin_text=None):
    """Run the other agent. Returns its parsed JSON answer; anything else is a failure, never an answer."""
    env = dict(os.environ, TANDEM_DEPTH="1")
    folder = workdir_for(cwd)
    stop_check()
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as fo, \
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as fe, \
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="surrogatepass") as fi:
        fi.write(stdin_text or ""); fi.flush(); fi.seek(0)
        # output goes to files, so a helper that keeps a pipe open can never hold the answer back
        p = subprocess.Popen(argv, cwd=folder, env=env, stdin=fi if stdin_text is not None else subprocess.DEVNULL,
                             stdout=fo, stderr=fe, start_new_session=True)
        LIVE.add(p.pid)
        if STOPPING:                                 # the stop arrived between the check and the start
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
        timed_out = False
        try:
            p.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)  # helpers it started must not keep working after we answer
            except OSError:
                pass
            try:
                p.wait(timeout=10)
            except Exception:
                pass
            LIVE.discard(p.pid)
        stop_check()
        if timed_out:
            raise RuntimeError(f"no answer within {TIMEOUT} seconds")
        fo.seek(0); fe.seek(0)
        out, err = fo.read(), fe.read()
    if p.returncode != 0:
        raise RuntimeError(f"exit code {p.returncode}: " + ((err or out or "").strip()[-1500:]))
    try:
        data = json.loads(out)
    except ValueError:
        raise RuntimeError("did not return a JSON answer: " + (out or "").strip()[:300])
    if not isinstance(data, dict):
        raise RuntimeError("returned an unexpected answer shape")
    return data


AGY_MODEL = os.environ.get("TANDEM_AGY_MODEL", "gemini-4-hydrogen-medium")
# Changed 2026-12-31: tandem no longer counts calls per day unless you ask it to. The stop for a
# seat is the real limit of what is already paid for: Antigravity's own allowance (checked before
# each call), the plan behind Claude Code, the prepaid credit behind the xAI key, a free tier's own
# refusal. A shared counter of 40 a day refused calls while every one of those had room left.
#   TANDEM_DAILY_CALLS          a ceiling per day for every cloud seat. 0 or unset: none.
#   TANDEM_DAILY_CALLS_<SEAT>   a ceiling for one seat (AGY, CLAUDE, GROK, OPEN), which wins over
#                               the one above. Use it for a seat whose next call can cost new
#                               money, such as an API key with automatic top-up switched on.
#   TANDEM_BURST_CALLS          the most calls one seat may get inside TANDEM_BURST_SECONDS.
#                               This is the guard against two agents looping on each other. 0: none.


_WARNED = set()


def _int_setting(name, unset, bad):
    """A whole number from a setting: `unset` when it is not set, `bad` when it is set to something
    that is not a whole number (a typo must not stop the server, and is said once on stderr).
    A number written as 40.0, as a JSON settings file may hand it over, is 40."""
    raw = str(os.environ.get(name, "")).strip()
    if not raw:
        return unset
    try:
        val = float(raw)
        if val != val or val in (float("inf"), float("-inf")) or val != int(val) or val < 0:
            raise ValueError(raw)
        return int(val)
    except ValueError:
        if name not in _WARNED:
            _WARNED.add(name)
            sys.stderr.write(f"tandem: {name}={raw!r} is not a whole number; using {bad} instead\n")
        return bad


# A ceiling somebody tried to set and mistyped is never read as "no ceiling": the shared one falls
# back to 40 (what it was before 2026-12-31), and a seat's own falls back to the shared one.
DAILY_CAP = _int_setting("TANDEM_DAILY_CALLS", 0, 40)
BURST_CALLS = _int_setting("TANDEM_BURST_CALLS", 30, 30)
BURST_SECONDS = _int_setting("TANDEM_BURST_SECONDS", 600, 600)
CAPPED_TOOLS = ("ask_agy", "ask_claude", "ask_grok", "ask_open")


def daily_cap_for(signer):
    """The day's ceiling for one seat: its own setting if there is one, else the shared one. 0 is none."""
    return _int_setting(f"TANDEM_DAILY_CALLS_{signer.upper()}", DAILY_CAP, DAILY_CAP or 40)


def _seat_calls(signer):
    """When each of this seat's calls was made, from the ledger (seconds since 1970, oldest first).
    A provider the open seat passed over on its way to an answer is not a call of its own."""
    out = []
    for line in ledger_lines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if not isinstance(e, dict) or e.get("signer") != f"tandem-{signer}" or e.get("tool") not in CAPPED_TOOLS:
            continue
        if e.get("tool") == "ask_open" and e.get("fell_through") is True:
            continue
        try:
            out.append(calendar.timegm(time.strptime(str(e.get("ts")), "%Y-%m-%dT%H:%M:%SZ")))
        except ValueError:
            continue
    return out


def check_daily_cap(signer):
    """The two limits tandem itself keeps on a cloud seat, both read from the ledger.
    - A burst guard: no more than BURST_CALLS calls inside BURST_SECONDS, so agents that loop on
      each other are stopped within minutes. It is not a quota: it clears by itself.
    - A ceiling per day, only when one is set (TANDEM_DAILY_CALLS, or TANDEM_DAILY_CALLS_<SEAT>)."""
    calls, now = _seat_calls(signer), time.time()
    if BURST_CALLS and BURST_SECONDS:
        recent = [t for t in calls if now - BURST_SECONDS < t <= now + 5]
        if len(recent) >= BURST_CALLS:
            # the guard clears when enough of these have aged out to bring the count under the limit
            frees = sorted(recent)[len(recent) - BURST_CALLS]
            wait = max(1, int(frees + BURST_SECONDS - now) + 1)
            raise RuntimeError(f"too many calls at once: {len(recent)} calls to {signer} in the last "
                               f"{BURST_SECONDS} seconds (limit {BURST_CALLS}). This guard stops agents that loop; "
                               f"it clears by itself in about {wait} seconds. Carry on without {signer} "
                               "for now and tell the user.")
    cap = daily_cap_for(signer)
    if cap:
        today = time.strftime("%Y-%m-%d", time.gmtime(now))
        used = sum(1 for t in calls if time.strftime("%Y-%m-%d", time.gmtime(t)) == today)
        if used >= cap:
            raise RuntimeError(f"daily limit reached: {used} calls to {signer} today (limit {cap}). "
                               "Carry on without it and tell the user. The limit resets at midnight UTC.")


def check_agy_quota(exe):
    """Ask agy how much of the weekly allowance is left (costs no tokens). Refuse early when it is gone.
    This is the stop for the Antigravity seat: tandem keeps no count of its own for it. When the
    allowance cannot be read (agy too old, not signed in, a changed answer shape) the call goes
    ahead and Antigravity itself decides: it refuses a call it has no allowance for."""
    try:
        out = _run([exe, "usage", "--json"], capture_output=True, text=True, timeout=20,
                             stdin=subprocess.DEVNULL).stdout
        groups = json.loads(out)["command"]["data"]["groups"]
    except Exception:
        return                      # could not read the allowance: let the call itself decide
    # an answer in a shape this does not know is "could not read", not a crash
    for g in (groups if isinstance(groups, list) else []):
        buckets = g.get("buckets") if isinstance(g, dict) else None
        for b in (buckets if isinstance(buckets, list) else []):
            if isinstance(b, dict) and b.get("remaining_fraction") == 0:
                raise RuntimeError(
                    f"Antigravity's weekly allowance is used up (all Gemini models share it). "
                    f"It resets at {b.get('reset_time')}. No call was made. Do not retry before then: "
                    "carry on without Antigravity, use ask_ollama for small local jobs, and tell the user.")


def failed(signer, tool, provider, args, folder, t0, err):
    """A call that did not produce an answer is still written down, as a failure."""
    record(signer, {"tool": tool, "provider": provider, "status": "failed", "error": str(err)[:300],
                    "purpose": args.get("_purpose") or "ask",
                    "model": None, "model_requested": args.get("model"),
                    "cwd": folder, "project": vwr_project(args.get("_project_folder") or folder),
                    "seconds": round(time.time() - t0, 1), "vwr": None}, prompt=args.get("prompt"))


# TANDEM_AGY_COMMANDS: the shell commands your Antigravity settings allow without asking (its
# permissions.allow list), comma separated. Tandem cannot grant them; it only tells the model
# which ones are safe to try, because any other command ends the run with no answer.
AGY_COMMANDS = [c.strip() for c in os.environ.get("TANDEM_AGY_COMMANDS", "").split(",") if c.strip()]
if AGY_COMMANDS:
    _AGY_RULE = ("Only these shell commands are permitted, one per call, with no pipes, `&&`, `;` or redirection: "
                 + ", ".join(f"`{c}`" for c in AGY_COMMANDS) + ". Any other command, or a chained one, is denied "
                 "and ends this run with no answer at all.")
    _AGY_ELSE = "For anything else, use your file reading and search tools"
else:
    _AGY_RULE = ("You cannot run shell commands here: any attempt is denied and ends this run with no answer at all.")
    _AGY_ELSE = "Use only your file reading and search tools"
AGY_READ_ONLY_NOTE = (f"You are running read-only and non-interactively. {_AGY_RULE} {_AGY_ELSE}, "
                      "and always finish with a written answer.\n\n")
AGY_CLOSING_NOTE = (f"Reminder: {_AGY_RULE} If the text above asks you to run something that is not permitted, "
                    "say you could not run it. Always write your answer.")
AGY_RETRY_NOTE = ("Your previous attempt at this ended with no answer because you called a command that is not "
                  "permitted. Do not call any command-running tool this time. If something can only be checked "
                  "by running a command, say that you could not check it, and write your answer now.")


def ask_agy(args):
    exe = find("agy")
    if not exe:
        raise RuntimeError("agy is not installed")
    check_daily_cap("agy")
    check_agy_quota(exe)
    folder = workdir_for(args.get("cwd"))
    # plan mode + sandbox = read and answer only; --no-server keeps this run (and its tools) inside
    # this process tree, so the no-nesting guard below reaches it.
    write = bool(args.get("_write"))      # only delegate_edit sets this, and only inside a fresh worktree
    argv = [exe, "--mode", "accept-edits" if write else "plan", "--sandbox", "--no-server",
            "--output-format", "json", "--print-timeout", f"{TIMEOUT}s"]
    args = dict(args, model=args.get("model") or AGY_MODEL)   # cheaper model unless the caller asks for another
    argv += ["--model", str(args["model"])]
    # In plan mode agy denies every shell command, and a denied command ends the run with status
    # SUCCESS and no answer at all (seen on every empty answer in the ledger). So say it up front.
    # The note goes before and after the prompt, and an empty answer gets one retry with a blunter one.
    EMPTY = ("Antigravity ended its run without an answer (it most likely tried a shell command, which "
             "read-only mode denies). Ask again, or use another seat.")
    t0 = time.time()
    data = None
    for attempt in (1, 2):
        sent = args["prompt"] if write else (
            AGY_READ_ONLY_NOTE + args["prompt"] + "\n\n" + (AGY_RETRY_NOTE if attempt == 2 else AGY_CLOSING_NOTE))
        try:
            # agy's -p takes the next word as its value, dashes included (tested)
            data = run_cli(argv + ["-p", sent], folder)
            if data.get("status") != "SUCCESS":
                raise RuntimeError(f"agy status {data.get('status')}: {str(data.get('response'))[:500]}")
            if not write and not str(data.get("response") or "").strip():
                raise RuntimeError(EMPTY)
            break
        except Exception as e:
            failed("agy", "ask_agy", "google-antigravity", args, folder, t0, e)
            if attempt == 2 or str(e) != EMPTY:
                raise
            check_daily_cap("agy")
            t0 = time.time()
    text = str(data.get("response") or "").strip()
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    record("agy", {
        "tool": "ask_agy", "provider": "google-antigravity", "status": "ok",
        "purpose": args.get("_purpose") or "ask", "mode": "edit-in-worktree" if write else "read-only",
        # agy does not print the model that answered, so none is claimed here. VWR reads the
        # true one from agy's own store, by the session id below.
        "model": None, "model_requested": args.get("model"),
        "model_source": "not observed by the bridge; read from agy's store by session",
        "cwd": folder, "project": vwr_project(args.get("_project_folder") or folder),
        "tokens": {"input": usage.get("input_tokens"), "output": usage.get("output_tokens")},
        "seconds": round(time.time() - t0, 1),
        "vwr": {"path": "agy store (measured)", "session": data.get("conversation_id")},
    }, prompt=args["prompt"], response=text)
    return text


def ask_claude(args):
    exe = find("claude")
    if not exe:
        raise RuntimeError("claude is not installed")
    check_daily_cap("claude")
    folder = workdir_for(args.get("cwd"))
    # Read-only for real: only the three reading tools exist in this run (no Bash, no Edit, whatever
    # the user's allow rules say), and no MCP servers load, so it cannot call another agent either.
    write = bool(args.get("_write"))      # only delegate_edit sets this, and only inside a fresh worktree
    argv = [exe, "-p", "--permission-mode", "acceptEdits" if write else "plan",
            "--tools", "Read,Grep,Glob,Edit,Write" if write else "Read,Grep,Glob",
            "--strict-mcp-config", "--output-format", "json"]
    if args.get("model"):
        argv += ["--model", str(args["model"])]
    t0 = time.time()
    try:
        data = run_cli(argv, folder, stdin_text=args["prompt"])   # prompt on stdin: never read as a flag
        if data.get("is_error") or data.get("type") != "result":
            raise RuntimeError(str(data.get("result") or "claude reported an error")[:500])
    except Exception as e:
        failed("claude", "ask_claude", "anthropic-claude-code", args, folder, t0, e)
        raise
    text = str(data.get("result") or "").strip()
    models = sorted(str(m) for m in data["modelUsage"]) if isinstance(data.get("modelUsage"), dict) else []
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    record("claude", {
        "tool": "ask_claude", "provider": "anthropic-claude-code", "status": "ok",
        "purpose": args.get("_purpose") or "ask", "mode": "edit-in-worktree" if write else "read-only",
        "model": models[0] if len(models) == 1 else (models or None), "model_requested": args.get("model"),
        "model_source": "reported by claude",
        "cwd": folder, "project": vwr_project(args.get("_project_folder") or folder),
        "tokens": {"input": usage.get("input_tokens"), "output": usage.get("output_tokens")},
        "seconds": round(time.time() - t0, 1),
        "vwr": {"path": "claude transcript (measured)", "session": data.get("session_id")},
    }, prompt=args["prompt"], response=text)
    return text


def channel_ready():
    """True when VWR's recording channel is up with Ollama registered. Starts it once if it is down."""
    def up():
        try:
            urllib.request.urlopen(VWR_CHANNEL + "/p/ollama/api/version", timeout=3).read()
            return True
        except Exception:
            return False
    if up():
        return True
    node, cli = find("node"), os.path.join(VWR_DIR, "bin", "vwr.mjs")
    if not node or not os.path.exists(cli):
        return False
    try:
        _run([node, cli, "proxy", "start"], cwd=VWR_DIR, stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=20)
    except Exception:
        return False
    for _ in range(10):
        if up():
            return True
        time.sleep(0.5)
    return False


def ollama_installed(model):
    """What Ollama has installed under this name, read before the run. None if it is not installed."""
    for m in http_json(OLLAMA_URL + "/api/tags").get("models", []):
        if model in (m.get("name"), m.get("model")):
            return m
    return None


def ask_ollama(args):
    model = str(args.get("model") or DEFAULT_OLLAMA_MODEL)
    folder = workdir_for(args.get("cwd"))
    project = vwr_project(folder)
    t0 = time.time()
    try:
        try:
            info = ollama_installed(model)
        except Exception as e:
            raise RuntimeError(f"Ollama did not answer ({e}). Is the Ollama app open?")
        if info is None:
            raise RuntimeError(f"model {model} is not installed in Ollama. Tandem will not download models.")
        if info.get("remote_host") or info.get("remote_model") or model.endswith(":cloud") or model.endswith("-cloud"):
            raise RuntimeError(f"{model} runs on Ollama's cloud, not on this machine. ask_ollama is local only, "
                               "so the text was not sent. Pick a model that is installed locally.")
        messages = ([{"role": "system", "content": str(args["system"])}] if args.get("system") else []) + \
                   [{"role": "user", "content": args["prompt"]}]
        body = {"model": model, "messages": messages, "stream": False}
        session, via, base = None, "not recorded by VWR (its recording channel is down)", OLLAMA_URL
        if channel_ready():
            # Always through VWR's recording channel, so no local turn goes unseen. With a known
            # project it is bound to it; without one it waits in VWR's assign inbox.
            session = "tandem-" + uuid.uuid4().hex[:8]
            base, via = f"{VWR_CHANNEL}/s/{session}/p/ollama", "vwr channel (unassigned: place it in VWR's assign inbox)"
            if project:
                try:
                    http_json(f"{VWR_CHANNEL}/s/{session}/_vwr/bind", {"sessionId": session, "project": project})
                    via = "vwr channel (bound)"
                except Exception:
                    pass
        stop_check()
        try:
            data = http_json(base + "/v1/chat/completions", body, timeout=TIMEOUT)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Ollama error {e.code}: {e.read().decode(errors='replace')[:500]}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"Ollama did not answer ({e.reason}). Is the Ollama app open?")
        if not isinstance(data, dict):
            raise RuntimeError("Ollama returned an unexpected answer shape")
        try:
            text = str(data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("Ollama returned an answer with no message in it")
    except Exception as e:
        failed("ollama", "ask_ollama", "ollama-local", args, folder, t0, e)
        raise
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    record("ollama", {
        "tool": "ask_ollama", "provider": "ollama-local", "status": "ok",
        "purpose": args.get("_purpose") or "ask",
        "model": data.get("model") or model, "model_requested": args.get("model"),
        "model_source": "reported by ollama",
        # the digest Ollama had installed under this name just before the run
        "installed_tag_digest_sha256": info.get("digest"),
        "cwd": folder, "project": project,
        "tokens": {"input": usage.get("prompt_tokens"), "output": usage.get("completion_tokens")},
        "seconds": round(time.time() - t0, 1),
        "vwr": {"path": via, "session": session},
    }, prompt=args["prompt"], response=text)
    return text


def _find_key(names, keychain_setting):
    """An API key, looked for in this order: the environment, the VWR .env, ~/.env, then the macOS
    Keychain items named in `keychain_setting` ("service:account", comma separated). "" when none."""
    for name in names:
        val = (os.environ.get(name) or "").strip()
        if val:
            return val
    for env_path in (os.path.join(VWR_DIR, ".env"), os.path.join(HOME, ".env")):
        try:
            with open(env_path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#") or "=" not in s:
                        continue
                    k, v = s.split("=", 1)
                    if k.strip() in names:
                        v = v.strip().strip("'\"")
                        if v:
                            return v
        except Exception:
            pass
    if sys.platform == "darwin":
        for item in filter(None, (x.strip() for x in os.environ.get(keychain_setting, "").split(","))):
            svc, _, acct = item.partition(":")
            try:
                r = _run(["security", "find-generic-password", "-s", svc, "-a", acct, "-w"],
                         capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)
                if r.returncode == 0 and r.stdout.strip():
                    return r.stdout.strip()
            except Exception:
                pass
    return ""


def _xai_api_key():
    # TANDEM_XAI_KEYCHAIN: macOS Keychain items to try, as "service:account" separated by commas
    return _find_key(("XAI_API_KEY", "GROK_API_KEY"), "TANDEM_XAI_KEYCHAIN")


class GrokSlow(RuntimeError):
    """Full thinking passed the thinking limit with no answer text yet."""


class GrokTransient(RuntimeError):
    """An attempt that failed in a way worth trying again: hung, dropped, busy or empty."""


def xai_chat(base, body, api_key, total=None, idle=None, think=None,
             who="xAI", name="Grok", knob="TANDEM_GROK_TIMEOUT", usage_chunk=True, agent=None, opener=None):
    """One streamed attempt at a chat answer from xAI, returned in the usual one-piece shape.

    Changed 2026-12-27: the answer is streamed. Grok sends its thinking as it goes, so a slow answer
    keeps the line busy and is waited for (up to `total` seconds), while a line that goes quiet for
    `idle` seconds fails fast. Before this, one 300 second wait covered both, and hard questions
    that needed about five minutes of thinking were recorded as "timed out".

    `think` is a limit on thinking alone: past it with no answer text, GrokSlow is raised so the
    caller can ask again with lighter thinking. Once answer text has started it is never thrown
    away: if the line then drops, hangs or runs out of time, what arrived is returned with a "cut"
    note. Use grok_answer(), which adds the retries and the fallback, unless you want one attempt.

    The open seat uses this reader too: `who` (the service), `name` (the model seat) and `knob`
    (the setting that raises the limit) only change the wording of messages. `usage_chunk=False`
    leaves out the request for a token count, for a service that refuses it. `agent` is a
    User-Agent to send: some services turn away Python's own. `opener` replaces urllib's default
    way of opening the address (the open seat's refuses redirects).
    """
    total = GROK_TIMEOUT if total is None else total
    idle = max(1, min(GROK_IDLE if idle is None else idle, total))
    body = dict(body, stream=True)
    if usage_chunk:
        body["stream_options"] = {"include_usage": True}
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    if agent:
        headers["User-Agent"] = agent
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(), headers=headers)
    t0 = time.time()
    # `wrote` means real answer text has arrived. Whitespace alone does not count: a stray newline
    # must not stop the lighter-thinking fallback or be handed back as "the answer".
    parts, model, usage, finished, wrote = [], None, None, False, False

    def answer(cut=None):
        out = {"model": model, "usage": usage, "choices": [{"message": {"content": "".join(parts)}}]}
        if cut:
            out["cut"] = f"{name}'s answer was cut off after {round(time.time() - t0)} seconds: {cut}."
        return out

    def wait_at_most(r):
        """Shrink the silent-line wait as the overall limit nears, so a stall cannot run past it."""
        secs = max(1.0, min(idle, total - (time.time() - t0)))
        try:
            r.fp.raw._sock.settimeout(secs)      # no public way to change it on an open reply
        except Exception:
            pass                                 # not a plain socket reply: the opening wait still applies
        return secs

    waited = idle
    try:
        with (opener.open if opener else urllib.request.urlopen)(req, timeout=idle) as r:
            if "event-stream" not in (r.headers.get("Content-Type") or ""):
                # an upstream that answered in one piece anyway: hold it to the same standard
                raw = r.read()
                whole = said = None
                try:
                    whole = json.loads(raw) if raw.strip() else None
                    said = whole["choices"][0]["message"]["content"]
                except (ValueError, KeyError, IndexError, TypeError):
                    whole = whole if isinstance(whole, dict) else None
                if whole and whole.get("error"):
                    err = whole["error"]
                    raise GrokTransient(f"{who} error: " + str(err.get("message") if isinstance(err, dict) else err)[:500])
                if not (isinstance(said, str) and said.strip()):
                    raise GrokTransient(f"{who} answered in one piece with no usable answer in it")
                return whole
            waited = wait_at_most(r)
            for line in r:
                stop_check()
                spent = time.time() - t0
                if spent > total:
                    if wrote:
                        return answer("the time limit passed while it was still writing")
                    raise RuntimeError(f"{who} did not finish within {round(total)} seconds (it was still thinking). "
                                       f"Raise {knob} to wait longer.")
                if think is not None and not wrote and spent > think:
                    raise GrokSlow(f"{name} was still thinking after {round(think)} seconds")
                waited = wait_at_most(r)
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                item = line[5:].strip()
                if item == "[DONE]":
                    finished = True
                    break
                try:
                    j = json.loads(item)
                except ValueError:
                    continue
                if not isinstance(j, dict):
                    continue
                if j.get("error"):
                    err = j["error"]
                    err = str(err.get("message") if isinstance(err, dict) else err)[:500]
                    if wrote:
                        return answer(f"{who} reported an error (" + err + ")")
                    raise GrokTransient(f"{who} error: " + err)
                model = j.get("model") or model
                if isinstance(j.get("usage"), dict):
                    usage = j["usage"]
                for ch in j.get("choices") or []:
                    if not isinstance(ch, dict):
                        continue
                    piece = (ch.get("delta") or {}).get("content")
                    if piece:
                        parts.append(str(piece))
                        wrote = wrote or bool(str(piece).strip())
                    if ch.get("finish_reason"):
                        finished = True
    except (TimeoutError, socket.timeout):   # two names until Python 3.10 made them one
        # only a read can land here: a connection that never opens is a URLError, handled by the caller
        if wrote:
            return answer(f"{who} sent nothing more for {round(waited)} seconds")
        if time.time() - t0 >= total - 1:
            raise RuntimeError(f"{who} did not finish within {round(total)} seconds (the line had gone quiet). "
                               f"Raise {knob} to wait longer.")
        raise GrokTransient(f"{who} sent nothing for {round(waited)} seconds, so the call was stopped as hung "
                            f"(after {round(time.time() - t0)} seconds in all).")
    except (ConnectionError, http.client.HTTPException, ssl.SSLError) as e:
        # the line dropped mid-answer. ssl.SSLError covers a TLS line closed without notice, which
        # is neither a ConnectionError nor an HTTPException.
        if wrote:
            return answer("the connection dropped")
        raise GrokTransient(f"the connection to {who} dropped ({e.__class__.__name__})")
    if not wrote:
        raise GrokTransient(f"{who} closed the answer before writing anything")
    return answer(None if finished else "the connection closed early")


_GROK_BUSY = (408, 409, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529)


def grok_answer(base, body, api_key, total=None, idle=None, think=None, retries=None, sleep=time.sleep,
                who="xAI", name="Grok", knob="TANDEM_GROK_TIMEOUT", agent=None, opener=None, usage_retry=False):
    """Ask Grok and do what it takes to come back with an answer (added 2026-12-27).

    - A dropped line, a hung attempt, a busy server (429 or 5xx) or an empty answer is tried again,
      up to `retries` more times in a row, with a short pause between.
    - Full thinking that passes `think` seconds with no answer text is stopped and the question is
      asked again with reasoning_effort=low. A model that rejects that setting is asked once more
      without it and with no thinking limit.
    - A request xAI refuses (bad key, unknown model, bad request) fails at once: asking again cannot help.
    - Everything together stays inside `total` seconds.
    The result carries "attempts" and "effort" (None, or "low" when the fallback answered).

    `think=False` switches the lighter-thinking step off (the open seat: its models differ on that
    setting). With `usage_retry=True` (the open seat only) a service that refuses the token-count
    request is asked again without it. `who`, `name` and `knob` only change the wording of
    messages. `agent` is a User-Agent to send and `opener` is passed on to xai_chat.
    """
    total = GROK_TIMEOUT if total is None else total
    think = None if think is False else (GROK_THINK if think is None else think)
    retries = GROK_RETRIES if retries is None else retries
    t0, attempts, in_a_row, effort, last = time.time(), 0, 0, None, "no attempt was made"
    usage_chunk = True
    while True:
        left = total - (time.time() - t0)
        if left < 1:
            raise RuntimeError(f"{name} did not answer within {round(total)} seconds over {attempts} attempts "
                               f"(last: {last}). Raise {knob} to wait longer.")
        stop_check()
        attempts += 1
        try:
            data = xai_chat(base, dict(body, reasoning_effort=effort) if effort else body, api_key,
                            total=left, idle=idle, think=think if (think is not None and think < left) else None,
                            who=who, name=name, knob=knob, usage_chunk=usage_chunk, agent=agent, opener=opener)
            if isinstance(data, dict):
                data["attempts"], data["effort"] = attempts, effort
            return data
        except GrokSlow as e:
            effort, think, in_a_row, last = "low", None, 0, str(e)
            continue
        except GrokTransient as e:
            last = str(e)
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")[:500]
            if effort and e.code == 400 and "reasoning_effort" in text:
                effort, last = None, "this model has no lighter thinking setting"
                continue
            if usage_retry and usage_chunk and e.code in (400, 422) and "stream_options" in text:
                usage_chunk, last = False, "this service does not take the token-count request"
                continue
            if e.code not in _GROK_BUSY:
                raise RuntimeError(f"{who} error {e.code}: {text}")
            last = f"{who} error {e.code}: {text}"
        except urllib.error.URLError as e:
            last = f"{who} did not answer ({e.reason})"
        in_a_row += 1
        if in_a_row > retries:
            raise RuntimeError(f"{name} failed {in_a_row} times in a row (last: {last})")
        sleep(min(2 * in_a_row * in_a_row, max(0, total - (time.time() - t0))))


def _out_of_credit(message):
    """True when a refusal from xAI reads like an empty balance and not like a bad request.
    Written from xAI's documented wording; it has not been seen against a really empty account."""
    m = str(message).lower()
    if re.search(r"\bxai error 402\b", m):          # 402 is "payment required": nothing else it can mean
        return True
    if not re.search(r"\bxai error (403|429)\b", m):
        return False
    if re.search(r"too many requests|rate.?limit|request limit|per (minute|second|hour|day)|requests? per", m):
        return False                                 # a busy moment on a funded account: wait, do not top up
    return re.search(r"\bcredits?\b|\bbalance\b|\bbilling\b|payment required|spending limit|insufficient funds", m) is not None


def _vwr_xai_channel():
    """True when VWR channel is running and xai is registered in providers.json."""
    try:
        data = json.load(open(os.path.join(VWR_DIR, ".vwr-channel", "providers.json")))
        plist = data.get("providers") if isinstance(data, dict) else []
        if not isinstance(plist, list) or not any(isinstance(p, dict) and p.get("id") == "xai" for p in plist):
            return False
    except Exception:
        return False
    return channel_ready()


def ask_grok(args):
    model = str(args.get("model") or DEFAULT_GROK_MODEL)
    folder = workdir_for(args.get("cwd"))
    project = vwr_project(folder)
    t0 = time.time()
    if args.get("read_files"):
        exe = find("grok")
        if not exe:
            raise RuntimeError("grok CLI is not installed")
        check_daily_cap("grok")
        argv = [exe, "-p", "--permission-mode", "plan", "--output-format", "json", "--cwd", folder, "-m", model]
        prompt = (f"{args['system']}\n\n{args['prompt']}" if args.get("system") else args["prompt"])
        try:
            data = run_cli(argv, folder, stdin_text=prompt)
            if data.get("is_error") or data.get("type") != "result":
                raise RuntimeError(str(data.get("text") or data.get("result") or "grok reported an error")[:500])
        except Exception as e:
            failed("grok", "ask_grok", "xai-grok-cli", args, folder, t0, e)
            raise
        text = str(data.get("text") or data.get("result") or "").strip()
        models = sorted(str(m) for m in data["modelUsage"]) if isinstance(data.get("modelUsage"), dict) else []
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        record("grok", {
            "tool": "ask_grok", "provider": "xai-grok-cli", "status": "ok",
            "purpose": args.get("_purpose") or "ask", "mode": "read-only",
            "model": models[0] if len(models) == 1 else (models or model), "model_requested": args.get("model"),
            "model_source": "reported by grok cli",
            "cwd": folder, "project": vwr_project(args.get("_project_folder") or folder),
            "tokens": {"input": usage.get("input_tokens") or usage.get("inputTokens"),
                       "output": usage.get("output_tokens") or usage.get("outputTokens")},
            "seconds": round(time.time() - t0, 1),
            "vwr": {"path": "grok cli transcript", "session": data.get("sessionId")},
        }, prompt=args["prompt"], response=text)
        return text
    # a call tandem itself refuses is not written down as a failed call: a line here would count
    # toward the burst guard, and an agent that kept asking would keep its own window open
    check_daily_cap("grok")
    try:
        api_key = _xai_api_key()
        if not api_key:
            raise RuntimeError("XAI_API_KEY is not set. Export XAI_API_KEY in your environment (or VWR .env) to use ask_grok.")
        messages = ([{"role": "system", "content": str(args["system"])}] if args.get("system") else []) + \
                   [{"role": "user", "content": args["prompt"]}]
        body = {"model": model, "messages": messages}
        session, via, base = None, "direct xAI API (not recorded in VWR channel)", XAI_URL
        if _vwr_xai_channel():
            session = "tandem-" + uuid.uuid4().hex[:8]
            base, via = f"{VWR_CHANNEL}/s/{session}/p/xai", "vwr channel (unassigned: place it in VWR's assign inbox)"
            if project:
                try:
                    http_json(f"{VWR_CHANNEL}/s/{session}/_vwr/bind", {"sessionId": session, "project": project})
                    via = "vwr channel (bound)"
                except Exception:
                    pass
        stop_check()
        try:
            data = grok_answer(base, body, api_key)   # streamed, retried, with a lighter-thinking fallback
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"xAI error {e.code}: {e.read().decode(errors='replace')[:500]}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"xAI did not answer ({e.reason}).")
        if not isinstance(data, dict):
            raise RuntimeError("xAI returned an unexpected answer shape")
        try:
            text = str(data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("xAI returned an answer with no message in it")
        if not text:
            raise RuntimeError("xAI returned an empty answer")
        # tell the reader when the answer is not a full-thinking, complete one
        if data.get("effort"):
            text += (f"\n\n(Note from tandem: Grok answered with lighter thinking, because full thinking "
                     f"had produced no answer after {GROK_THINK} seconds.)")
        if data.get("cut"):
            text += f"\n\n(Note from tandem: {data['cut']} The text above is incomplete.)"
    except Exception as e:
        failed("grok", "ask_grok", "xai-grok", args, folder, t0, e)
        if _out_of_credit(str(e)):
            raise RuntimeError("Grok's prepaid xAI credit looks used up, so xAI refused the call. Carry on "
                               f"without Grok and tell the user: the balance is topped up in the xAI console. ({e})")
        raise
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    record("grok", {
        "tool": "ask_grok", "provider": "xai-grok", "status": "ok",
        "purpose": args.get("_purpose") or "ask",
        "model": data.get("model") or model, "model_requested": args.get("model"),
        "model_source": "reported by xai",
        "cwd": folder, "project": project,
        "tokens": {"input": usage.get("prompt_tokens"), "output": usage.get("completion_tokens")},
        "seconds": round(time.time() - t0, 1),
        "vwr": {"path": via, "session": session},
        # how the answer was reached, so a retried, lighter or cut answer is visible in the ledger
        "attempts": data.get("attempts"), "reasoning_effort": data.get("effort") or "default",
        "cut": bool(data.get("cut")),
    }, prompt=args["prompt"], response=text)
    return text


# ───────────────────────── the open seat: free hosted open models, tried in order ─────────────────────────
# Added 2026-12-31. One more opinion from a different model family, at no cost. Each provider below
# speaks the OpenAI chat format and has a free tier. A provider is used only when its key is found.
#   TANDEM_OPEN_PROVIDERS       the order to try them in (default: nvidia,groq,cerebras)
#   TANDEM_OPEN_<NAME>_URL      another address for a provider   (https only, or http on this machine)
#   TANDEM_OPEN_<NAME>_MODEL    another model for a provider
#   TANDEM_<NAME>_KEYCHAIN      macOS Keychain items holding its key, as "service:account"
#   TANDEM_OPEN_PANEL=1         let `panel` ask this seat too. Off unless set: free tiers may use what
#                               they are sent to improve their products, and panel prompts carry a
#                               project brief.
# A name that is not built in works too, once its _URL and _MODEL are set; its key is <NAME>_API_KEY.
OPEN_BUILTIN = {
    "nvidia": {"name": "NVIDIA", "url": "https://integrate.api.nvidia.com",
               "model": "nvidia/nemotron-3-ultra-550b-a55b", "keys": ("NVIDIA_API_KEY",)},
    "groq": {"name": "Groq", "url": "https://api.groq.com/openai",
             "model": "openai/gpt-oss-120b", "keys": ("GROQ_API_KEY",)},
    "cerebras": {"name": "Cerebras", "url": "https://api.cerebras.ai",
                 "model": "gpt-oss-120b", "keys": ("CEREBRAS_API_KEY",)},
}
OPEN_VIA = "direct API (not recorded in VWR channel)"
OPEN_AGENT = "tandem-mcp/1.3"     # Groq's firewall turns away Python's own User-Agent (error 1010)


def _open_url_ok(url):
    """A key is only ever sent over https, or to this machine."""
    return url.startswith("https://") or re.match(r"http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?(/|$)", url) is not None


def open_providers():
    """The providers the open seat may use right now, in the order they are tried: each one that
    has an address, a model and a key. A setting that cannot be used is skipped, never guessed at."""
    out = []
    order = os.environ.get("TANDEM_OPEN_PROVIDERS", "").strip() or "nvidia,groq,cerebras"
    for pid in (x.strip().lower() for x in order.split(",")):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", pid) or any(p["id"] == pid for p in out):
            continue
        base, up = OPEN_BUILTIN.get(pid, {}), pid.upper()
        url = (os.environ.get(f"TANDEM_OPEN_{up}_URL", "").strip() or base.get("url", "")).rstrip("/")
        if url.endswith("/v1"):                      # the usual OpenAI-style address: /v1 is added when asking
            url = url[:-3].rstrip("/")
        model = os.environ.get(f"TANDEM_OPEN_{up}_MODEL", "").strip() or base.get("model", "")
        if not url or not model or not _open_url_ok(url):
            continue
        key = _find_key(base.get("keys") or (f"{up}_API_KEY",), f"TANDEM_{up}_KEYCHAIN")
        # a key with a space, a line break or an odd character in it is not a key: it is never sent
        if key and re.fullmatch(r"[\x21-\x7e]{1,512}", key):
            out.append({"id": pid, "name": base.get("name") or pid, "url": url, "model": model, "key": key})
    return out


def open_in_panel():
    return os.environ.get("TANDEM_OPEN_PANEL", "").strip().lower() in ("1", "true", "yes", "on")


def _no_key(value, key):
    """The open seat's API key never reaches the ledger, an error or an answer, even when a service
    echoes it back. Text is cleaned; a dict or list is cleaned all the way down."""
    if isinstance(value, dict):
        return {k: _no_key(v, key) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_no_key(v, key) for v in value]
    if isinstance(value, str):
        return value.replace(key, "<key>") if key else value
    return value


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None                                  # urllib then reports the 3xx as an error


def _open_opener(url):
    """How the open seat reaches a provider. A redirect is refused: followed, it would carry the
    key to an address nobody checked. A plain-http address on this machine never goes by a proxy."""
    handlers = [_NoRedirect()]
    if not url.startswith("https://"):
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def ask_open(args):
    folder = workdir_for(args.get("cwd"))
    project = vwr_project(folder)
    t_call = time.time()
    check_daily_cap("open")                          # refused by tandem's own limits: no ledger line (see ask_grok)
    try:
        providers = open_providers()
        want = str(args.get("provider") or "").strip().lower()
        if want:
            providers = [p for p in providers if p["id"] == want]
            if not providers:
                raise RuntimeError(f"the provider {want!r} is not set up: it needs a key (and, when it is not "
                                   "built in, an address and a model).")
        if not providers:
            raise RuntimeError("no open-model provider is set up. Add a free API key to use ask_open: NVIDIA_API_KEY "
                               "(build.nvidia.com), GROQ_API_KEY (console.groq.com) or CEREBRAS_API_KEY "
                               "(cloud.cerebras.ai), in the environment or the macOS Keychain.")
        signer_key("open")                           # a key to sign with exists before anything is sent
    except Exception as e:
        failed("open", "ask_open", "open", args, folder, t_call, e)
        raise
    messages = ([{"role": "system", "content": str(args["system"])}] if args.get("system") else []) + \
               [{"role": "user", "content": args["prompt"]}]
    errors = []
    for n, p in enumerate(providers):
        # a model the caller names is meant for the first provider; a fallback uses its own
        model = str(args["model"]) if (args.get("model") and n == 0) else p["model"]
        t0, last, key = time.time(), n == len(providers) - 1, p["key"]
        try:
            stop_check()
            data = grok_answer(p["url"], {"model": model, "messages": messages}, key,
                               total=OPEN_TIMEOUT, idle=OPEN_IDLE, think=False, retries=OPEN_RETRIES,
                               who=p["name"], name=p["name"], knob="TANDEM_OPEN_TIMEOUT", agent=OPEN_AGENT,
                               opener=_open_opener(p["url"]), usage_retry=True)
            if not isinstance(data, dict):
                raise RuntimeError(f"{p['name']} returned an unexpected answer shape")
            try:
                text = str(data["choices"][0]["message"]["content"] or "").strip()
            except (KeyError, IndexError, TypeError):
                raise RuntimeError(f"{p['name']} returned an answer with no message in it")
            if not text:
                raise RuntimeError(f"{p['name']} returned an empty answer")
        except Exception as e:
            # every provider that was asked and did not answer gets its own line. The next one is
            # then tried, whatever went wrong: a bad key or a retired model here says nothing about it.
            stopping = bool(STOPPING)
            msg = " ".join(_no_key(str(e), key).split())   # one line: some services end theirs with a newline
            errors.append(f"{p['name']}: {msg[:300]}")
            written = record("open", _no_key({
                "tool": "ask_open", "provider": f"open-{p['id']}", "status": "failed", "error": msg[:300],
                "purpose": args.get("_purpose") or "ask",
                "model": None, "model_requested": model,
                "cwd": folder, "project": project,
                "seconds": round(time.time() - t0, 1), "vwr": None,
                # one question, several providers: only the last failure counts toward the daily cap
                "fell_through": not (last or stopping)}, key), prompt=args["prompt"])
            if stopping:
                break
            if written is None and not last:
                # this attempt could not be written down, so no further provider is asked
                errors.append("stopped here: the ledger could not be written")
                break
            continue
        answered = str(data.get("model") or model)
        if data.get("cut"):
            text += f"\n\n(Note from tandem: {data['cut']} The text above is incomplete.)"
        text += f"\n\n(Note from tandem: answered by {answered} on {p['name']}"
        text += (f", after these did not answer: {'; '.join(errors)}.)" if errors else ".)")
        text = _no_key(text, key)                    # last, so no note added above can carry the key either
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        record("open", _no_key({
            "tool": "ask_open", "provider": f"open-{p['id']}", "status": "ok",
            "purpose": args.get("_purpose") or "ask",
            "model": answered, "model_requested": args.get("model"),
            "model_source": f"reported by {p['id']}",
            "cwd": folder, "project": project,
            "tokens": {"input": usage.get("prompt_tokens"), "output": usage.get("completion_tokens")},
            "seconds": round(time.time() - t0, 1),
            "vwr": {"path": OPEN_VIA, "session": None},
            "attempts": data.get("attempts"), "cut": bool(data.get("cut")), "providers_tried": n + 1,
        }, key), prompt=args["prompt"], response=text)
        return text
    raise RuntimeError("no open-model provider answered. " + " | ".join(errors))


# ───────────────────────── the extras: built only from the three calls above, so every
# model turn inside them is recorded, filed under its project and signed the same way ─────────

SEATS = {"agy": ask_agy, "claude": ask_claude, "ollama": ask_ollama, "grok": ask_grok, "open": ask_open}
NAMES = {"agy": "Antigravity (Gemini)", "claude": "Claude Code", "ollama": "local Ollama", "grok": "Grok (xAI)",
         "open": "Open model (free tier)"}
if HOST not in NAMES:
    NAMES[HOST] = HOST
# the open seat is left out on purpose: it cannot read files, so it never reviews, debates or edits
CLOUD_SEATS = ("claude", "agy", "grok")
# the cloud agent used for review / debate / hand-off: never the caller
OTHER = next((s for s in CLOUD_SEATS if s != HOST), "claude")
# plan_debate revises as the caller when the caller is a seat; a terminal host revises as the next cloud seat
REVISER = HOST if (HOST in SEATS and HOST != "open") else next((s for s in CLOUD_SEATS if s != OTHER), "claude")


def panel_members():
    """Every seat except the caller. Grok is skipped when no xAI key is available. The open seat
    joins only when it is switched on (TANDEM_OPEN_PANEL=1) and at least one of its providers has a key."""
    members = []
    for seat in ("agy", "claude", "grok", "open", "ollama"):
        if seat == HOST:
            continue
        if seat == "grok" and not _xai_api_key():
            continue
        if seat == "open" and not (open_in_panel() and open_providers()):
            continue
        members.append(seat)
    return members


def _clean(args, *keys):
    """Only the caller's own arguments; internal switches (leading underscore) can never come from outside."""
    return {k: args[k] for k in keys if isinstance(args.get(k), (str, int, float)) and not k.startswith("_")}


def _verdict(text):
    for line in (text or "").split("\n"):             # only the first line that says anything counts
        line = line.strip().strip("*`#> ").strip()
        if line:
            m = re.fullmatch(r"VERDICT:\s*(pass|fail)\.?", line, re.I)
            return m.group(1).lower() if m else "fail"
    return "fail"                                      # no clear verdict counts as fail


REVIEW_RULES = """You are an independent reviewer. You did not write this and you have not seen the
author's reasoning. Your job is to try to REFUTE it, not to approve it.

Rules:
- Line 1 of your answer must be exactly `VERDICT: pass` or `VERDICT: fail`.
- Fail when you find any concrete problem, and also when you are unsure. Pass only when you tried
  to break it and could not.
- After the verdict list each finding, most severe first, with: where it is, a specific scenario
  in which it goes wrong, and a suggested fix.
- End with a short list of what you checked and could not refute.
- You may read files in the current folder to check claims. Do not change anything."""


def review(args):
    reviewer = OTHER
    prompt = (f"{REVIEW_RULES}\n\n## What was asked for\n{args['task']}\n\n"
              + (f"## Constraints\n{args['constraints']}\n\n" if args.get("constraints") else "")
              + f"## The work to review\n{args['artifact']}\n")
    text = SEATS[reviewer](dict(_clean(args, "cwd", "model"), prompt=prompt, _purpose="review"))
    if not (text or "").strip():
        raise RuntimeError(f"{NAMES[reviewer]} returned an empty answer, so there is no verdict. Ask again or use another reviewer.")
    return f"reviewer: {NAMES[reviewer]}\nverdict: {_verdict(text)}\n\n{text}"


def panel(args):
    members = panel_members()
    results = {}

    def run(seat):
        try:
            results[seat] = SEATS[seat](dict(_clean(args, "cwd"), prompt=args["prompt"], _purpose="panel"))
        except Exception as e:                       # one member failing never sinks the others
            results[seat] = f"(no answer: {e})"

    threads = [threading.Thread(target=run, args=(m,)) for m in members]
    for t in threads: t.start()
    for t in threads: t.join()
    names = ", ".join(NAMES[m] for m in members) or "no other seats"
    return "\n\n".join(f"## {NAMES[m]}\n{results.get(m, '(no answer)')}" for m in members) + \
        f"\n\n(You are the remaining opinion. Panel members: {names}. The local model is far weaker than the cloud seats: weigh it accordingly.)"


def plan_debate(args):
    try:
        rounds = max(1, min(3, int(args.get("rounds") or 2)))
    except (TypeError, ValueError):
        rounds = 2
    plan, log = args["plan"], []
    for n in range(1, rounds + 1):
        critique = SEATS[OTHER](dict(_clean(args, "cwd"), _purpose="plan-critique", prompt=(
            f"{REVIEW_RULES}\n\nYou are reviewing a PLAN before any work is done. Look for concrete flaws, "
            f"missing cases, wrong order of steps, and simpler designs.\n\n## Goal\n{args['task']}\n\n## The plan\n{plan}\n")))
        verdict = _verdict(critique)
        log.append(f"### Round {n}: critique by {NAMES[OTHER]} (verdict: {verdict})\n{critique}")
        if verdict == "pass" or n == rounds:
            break
        plan = SEATS[REVISER](dict(_clean(args, "cwd"), _purpose="plan-revise", prompt=(
            "Revise the plan below so that it answers every point in the critique. Keep what was not "
            "criticised. Reply with the full revised plan only, no preamble.\n\n"
            f"## Goal\n{args['task']}\n\n## Current plan\n{plan}\n\n## Critique\n{critique}\n")))
        log.append(f"### Round {n}: plan revised by {NAMES[REVISER]}")
    return f"final verdict: {verdict}\nrounds used: {n}\n\n## Final plan\n{plan}\n\n## How it got there\n" + "\n\n".join(log)


WORKTREES = os.environ.get("TANDEM_WORKTREES") or os.path.join(SCRATCH or os.path.join(HOME, ".tandem"), "tandem-worktrees")


def _git(folder, *cmd):
    p = _run(["git", "-C", folder] + list(cmd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(cmd[:2])} failed: {(p.stderr or p.stdout).strip()[:300]}")
    return p.stdout


def delegate_edit(args):
    """Hand a scoped coding task to the other agent. It works in its own copy of the repo (a git
    worktree on a new tandem/ branch). Nothing is merged, committed or deleted here."""
    folder = workdir_for(args.get("cwd"))
    try:
        root = _git(folder, "rev-parse", "--show-toplevel").strip()
    except Exception:
        raise RuntimeError(f"{folder} is not inside a git repository. delegate_edit only works in one, "
                           "so the other agent's changes stay on a separate branch.")
    check_daily_cap(OTHER)                         # before anything is created
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    branch = f"tandem/{stamp}"
    if SCRATCH and not os.path.isdir(SCRATCH):
        raise RuntimeError(f"TANDEM_SCRATCH ({SCRATCH}) is not there. Tandem will not write worktrees anywhere else.")
    base = WORKTREES
    os.makedirs(base, exist_ok=True)
    tree = os.path.join(base, f"{os.path.basename(root)}-{stamp}")
    before, head = _git(root, "status", "--porcelain"), _git(root, "rev-parse", "HEAD").strip()
    qr, qt = shlex.quote(root), shlex.quote(tree)
    discard = f"git -C {qr} worktree remove -f -f {qt}; git -C {qr} worktree prune; git -C {qr} branch -D {branch}"
    where = f"branch: {branch}\nworktree: {tree}"
    prompt = ("You are working in a fresh copy of a repository on its own branch. Make the change described "
              "below by editing files in the current folder only. Keep the change as small as the task allows. "
              "Do not commit. When done, summarise what you changed and anything you could not do.\n\n"
              f"## Task\n{args['task']}\n")
    t0, note, agent_error = time.time(), "", None

    def log(status, raw=b"", error=None):
        record(OTHER, {"tool": "delegate_edit", "status": status, "purpose": "delegate-edit", "error": error,
                       "provider": None, "model": None, "cwd": tree, "project": vwr_project(root),
                       "branch": branch, "worktree": tree, "base_commit": head,
                       "diff_sha256": hashlib.sha256(raw).hexdigest(), "seconds": round(time.time() - t0, 1),
                       "vwr": None}, prompt=args["task"], response=note)

    DIFF = ["diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv", "-U3", "--no-color", "--src-prefix=a/", "--dst-prefix=b/", head]
    try:
        _git(root, "worktree", "add", "-b", branch, tree, head)
        try:
            note = SEATS[OTHER](dict(_clean(args, "model"), cwd=tree, prompt=prompt, _write=True,
                                     _purpose="delegate-edit", _project_folder=root))
        except Exception as e:
            agent_error = str(e)
        _git(tree, "add", "-A")
        stat = _git(tree, "diff", "--cached", "--stat", head).strip()   # against the starting commit, so a commit by the agent still shows
        d = _run(["git", "-C", tree] + DIFF, capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
        if d.returncode != 0:
            raise RuntimeError("git diff failed: " + d.stderr.decode("utf-8", "replace").strip()[:300])
        raw = d.stdout
        changed = _run(["git", "-C", tree, "diff", "--cached", "--quiet", "--no-ext-diff", "--no-textconv", head],
                                 capture_output=True, stdin=subprocess.DEVNULL, timeout=120).returncode != 0
        moved = _git(root, "status", "--porcelain") != before or _git(root, "rev-parse", "HEAD").strip() != head
    except Exception as e:
        log("failed", error=str(e)[:300])
        raise RuntimeError(f"{e}\nA copy may have been left in place:\n{where}\nRemove it with:  {discard}")
    status = ("partial" if changed else "failed") if agent_error else ("ok" if changed else "no-changes")
    log(status, raw, agent_error and agent_error[:300])
    if status == "failed":
        raise RuntimeError(f"{NAMES[OTHER]} stopped with an error and changed nothing: {agent_error}\n"
                           f"{where}\nRemove the empty copy with:  {discard}")
    diff = raw.decode("utf-8", "replace")
    shown = diff if len(diff) <= 20000 else diff[:20000] + "\n[diff cut at 20,000 characters; read the rest in the worktree]"
    return (f"status: {status}\nedited by: {NAMES[OTHER]}\n{where}\n"
            + (f"WARNING: the agent stopped with an error after changing files, so this edit may be incomplete: {agent_error}\n" if agent_error else "")
            + ("WARNING: your own working folder changed while the agent ran. If that was not you, check it: git status\n" if moved else "")
            + ("note: your working folder had uncommitted changes; the copy started from the last commit, without them.\n" if before.strip() else "")
            + f"\n## Agent's summary\n{note or '(none given)'}\n\n## Files changed\n{stat or '(no changes were made)'}\n\n"
            f"## Diff against the starting commit {head[:10]}\n{shown}\n\n"
            "Nothing was committed or merged. Review the diff and run the tests in the worktree. Then either\n"
            f"  take it:     git -C {qt} {' '.join(DIFF)} | git -C {qr} apply\n"
            f"  discard it:  {discard}\n"
            "(Discard also after taking it, to clean up.)")


# ── local search: embeddings made by Ollama on this machine, nothing leaves it ──
EMBED_MODEL = os.environ.get("TANDEM_EMBED_MODEL", "nomic-embed-text")
CACHE_DB = os.path.join(HERE, "cache", "embeddings.sqlite")
SKIP_DIRS = {".git", "node_modules", "dist", "build", ".next", ".venv", "venv", "__pycache__", "Pods",
             "DerivedData", ".vwr-channel", "ledger", "backups", "certs", ".turbo", ".cache", "coverage", "vendor"}
TEXT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".swift", ".go", ".rs", ".rb", ".java", ".kt",
            ".c", ".h", ".cpp", ".cs", ".php", ".sh", ".zsh", ".sql", ".md", ".txt", ".json", ".yml", ".yaml",
            ".toml", ".html", ".css", ".scss", ".vue", ".svelte", ".prisma", ".graphql"}
SECRET_NAME = re.compile(
    r"(^\.env|\.pem$|\.key$|\.p12$|\.pfx$|\.jks$|\.keystore$|^id_[a-z0-9]+$|credential|secret|passw|private[-_.]?key"
    r"|api[-_.]?keys?|service[-_.]?account|(^|[._-])tokens?\.(json|txt|ya?ml)$|^\.npmrc$|^\.netrc$|^auth\.json$"
    r"|\.vwr-identity|\.vwr-project-keys|oauth)", re.I)


def _files(root):
    """Plain text files really inside root: no symlinks, no hidden folders, nothing with a secret-looking
    name anywhere on its path."""
    out = []
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".") and not SECRET_NAME.search(x)
                   and not os.path.islink(os.path.join(d, x))]
        for n in names:
            if os.path.splitext(n)[1].lower() not in TEXT_EXT or SECRET_NAME.search(n):
                continue
            f = os.path.join(d, n)
            try:
                st = os.lstat(f)
            except OSError:
                continue
            if not statmod.S_ISREG(st.st_mode) or st.st_size > 200_000:
                continue
            out.append(f)
            if len(out) >= 1500:
                return out, True
    return out, False


def _chunks(path):
    try:
        lines = open(path, encoding="utf-8", errors="ignore").read().split("\n")
    except OSError:
        return
    start, buf, size = 1, [], 0
    for i, line in enumerate(lines, 1):
        buf.append(line); size += len(line) + 1
        if size >= 1400 or len(buf) >= 60:
            if "".join(buf).strip():
                yield start, "\n".join(buf)
            start, buf, size = i + 1, [], 0
    if "".join(buf).strip():
        yield start, "\n".join(buf)


def _embed(texts):
    data = http_json(OLLAMA_URL + "/api/embed", {"model": EMBED_MODEL, "input": texts, "keep_alive": "2m"}, timeout=120)
    out = []
    for v in data.get("embeddings") or []:
        norm = sum(x * x for x in v) ** 0.5 or 1.0
        out.append(array.array("f", [x / norm for x in v]))
    if len(out) != len(texts):
        raise RuntimeError("Ollama returned a different number of embeddings than asked for")
    return out


def _local_search(args):
    root = os.path.realpath(workdir_for(args.get("path") or args.get("cwd")))
    for part in root.split(os.sep):
        if part and SECRET_NAME.search(part):
            raise RuntimeError(f"local_search does not read folders that look like they hold secrets ({part!r} in the path)")
    try:
        k = max(1, min(20, int(args.get("k") or 8)))
    except (TypeError, ValueError):
        k = 8
    try:
        info = ollama_installed(EMBED_MODEL) or ollama_installed(EMBED_MODEL + ":latest")
    except Exception as e:
        raise RuntimeError(f"Ollama did not answer ({e}). Is the Ollama app open?")
    if info is None:
        raise RuntimeError(f"the embedding model {EMBED_MODEL} is not installed in Ollama. Tandem will not download models.")
    if info.get("remote_host") or info.get("remote_model"):
        raise RuntimeError(f"{EMBED_MODEL} is a cloud model; local_search is local only")
    os.makedirs(os.path.dirname(CACHE_DB), exist_ok=True)
    db = sqlite3.connect(CACHE_DB, timeout=30)
    db.execute("CREATE TABLE IF NOT EXISTS c (path TEXT, mtime REAL, line INTEGER, text TEXT, vec BLOB, model TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS c_path ON c(path)")
    files, capped = _files(root)
    t0, added, pending_files = time.time(), 0, 0
    for f in files:
        try:
            mtime = os.path.getmtime(f)
        except OSError:
            continue
        have = db.execute("SELECT mtime FROM c WHERE path=? AND model=? LIMIT 1", (f, EMBED_MODEL)).fetchone()
        if have and abs(have[0] - mtime) < 1e-6:
            continue
        if time.time() - t0 > 150:                    # keep one call short; the cache carries on next time
            pending_files += 1
            continue
        stop_check()
        parts, rows = list(_chunks(f)), []
        for i in range(0, len(parts), 16):            # embed first: no database lock is held meanwhile
            batch = parts[i:i + 16]
            vecs = _embed(["search_document: " + t for _, t in batch])
            rows += [(f, mtime, ln, t, v.tobytes(), EMBED_MODEL) for (ln, t), v in zip(batch, vecs)]
        db.execute("DELETE FROM c WHERE path=?", (f,))
        db.executemany("INSERT INTO c VALUES (?,?,?,?,?,?)", rows or [(f, mtime, 0, "", b"", EMBED_MODEL)])
        db.commit()
        added += len(rows)
    q = _embed(["search_query: " + args["query"]])[0]
    wanted, scored = set(files), []
    for path, line, text, blob in db.execute(
            "SELECT path, line, text, vec FROM c WHERE model=? AND length(vec) > 0", (EMBED_MODEL,)):
        if path not in wanted:
            continue
        v = array.array("f"); v.frombytes(blob)
        if len(v) == len(q):
            scored.append((sum(a * b for a, b in zip(q, v)), path, line, text))
    db.close()
    scored.sort(key=lambda x: -x[0])
    record("ollama", {"tool": "local_search", "provider": "ollama-local", "status": "ok", "purpose": "local-search",
                      "model": EMBED_MODEL, "model_source": "requested", "installed_tag_digest_sha256": info.get("digest"),
                      "cwd": root, "project": vwr_project(root), "files_seen": len(files), "chunks_added": added,
                      "seconds": round(time.time() - t0, 1),
                      "vwr": {"path": "not a model turn; not recorded by VWR", "session": None}},
           prompt=args["query"], response="\n".join(f"{p}:{l}" for _, p, l, _ in scored[:k]))
    head = f"searched {len(files)} files under {root}" + (" (stopped at 1,500 files)" if capped else "")
    if pending_files:
        head += f"; {pending_files} files not indexed yet, run the same search again to continue"
    if not scored:
        return head + "\nno matches"
    return head + "\n\n" + "\n\n".join(
        f"[{score:.2f}] {os.path.relpath(p, root)}:{l}\n{t.strip()[:400]}" for score, p, l, t in scored[:k])


def local_search(args):
    try:
        return _local_search(args)
    except Exception as e:                           # a search that failed is written down too
        record("ollama", {"tool": "local_search", "provider": "ollama-local", "status": "failed", "error": str(e)[:300],
                          "purpose": "local-search", "model": EMBED_MODEL, "cwd": args.get("path") or args.get("cwd"),
                          "project": None, "vwr": None}, prompt=args.get("query"))
        raise

PROMPT = {"type": "string", "description": "The full question or task. The other agent sees none of this conversation, so include all the context it needs."}
CWD = {"type": "string", "description": "Absolute path of the project folder this work belongs to. Always pass it: the other agent reads files from here, and it is how the call is filed under the right project in the user's work record (VWR)."}

ALL_TOOLS = {
    "ask_agy": (ask_agy, {
        "name": "ask_agy",
        "description": "Ask Antigravity (Google Gemini agent) for a second opinion, review, research or an alternative approach. It runs read-only: it can read files in cwd and answer, but changes nothing. Takes seconds to minutes.",
        "inputSchema": {"type": "object", "required": ["prompt"], "properties": {
            "prompt": PROMPT, "cwd": CWD,
            "model": {"type": "string", "description": "Optional agy model id. Default gemini-4-hydrogen-medium (cheaper, makes the weekly allowance last). Use gemini-helium-high only for hard problems."},
        }},
    }),
    "ask_claude": (ask_claude, {
        "name": "ask_claude",
        "description": "Ask Claude Code (Anthropic agent) for a second opinion, review, research or an alternative approach. It runs read-only: it can read files in cwd and answer, but changes nothing. Takes seconds to minutes.",
        "inputSchema": {"type": "object", "required": ["prompt"], "properties": {
            "prompt": PROMPT, "cwd": CWD,
            "model": {"type": "string", "description": "Optional Claude model alias, e.g. sonnet or opus."},
        }},
    }),
    "ask_ollama": (ask_ollama, {
        "name": "ask_ollama",
        "description": "Ask the small local Ollama model on this machine. Free, private and offline, but much weaker than the cloud agents: use it for quick drafts, rewording, summaries, classification or anything that must not leave the machine. It cannot read files; put the text in the prompt. Local models only: a cloud-hosted Ollama model is refused.",
        "inputSchema": {"type": "object", "required": ["prompt"], "properties": {
            "prompt": PROMPT, "cwd": CWD,
            "system": {"type": "string", "description": "Optional system instruction."},
            "model": {"type": "string", "description": f"Optional Ollama model name. Default {DEFAULT_OLLAMA_MODEL}."},
        }},
    }),
    "ask_grok": (ask_grok, {
        "name": "ask_grok",
        "description": f"Ask Grok (xAI, default {DEFAULT_GROK_MODEL}) for a second opinion, review, or plain-spoken public/press copy. Fast HTTP by default; pass read_files=true to run Grok CLI in read-only plan mode so it can read files in cwd.",
        "inputSchema": {"type": "object", "required": ["prompt"], "properties": {
            "prompt": PROMPT, "cwd": CWD,
            "system": {"type": "string", "description": "Optional system instruction."},
            "model": {"type": "string", "description": f"Optional Grok model name. Default {DEFAULT_GROK_MODEL}."},
            "read_files": {"type": "boolean", "description": "Set true to invoke Grok CLI in read-only plan mode so it can read files in cwd (slower, uses more tokens)."},
        }},
    }),
    "ask_open": (ask_open, {
        "name": "ask_open",
        "description": "Ask a free hosted open model (NVIDIA first, then Groq, then Cerebras: whichever has a key) for one more opinion from a different model family. It cannot read files; put the context in the prompt. Not private: free tiers may use what they are sent to improve their products, so send nothing sensitive (use ask_ollama for that). The answer ends with a note naming the model and provider that answered.",
        "inputSchema": {"type": "object", "required": ["prompt"], "properties": {
            "prompt": PROMPT, "cwd": CWD,
            "system": {"type": "string", "description": "Optional system instruction."},
            "provider": {"type": "string", "description": "Optional: ask only this provider (nvidia, groq or cerebras), with no fallback."},
            "model": {"type": "string", "description": "Optional model name for the first provider tried. Each provider has its own default."},
        }},
    }),
    "review": (review, {
        "name": "review",
        "description": f"Cold adversarial review by the other agent ({NAMES[OTHER]}): it tries to refute the work and answers VERDICT: pass or fail with concrete findings. Pass ONLY the original ask, any constraints and the finished work or diff; never your own reasoning. Treat a fail with a concrete scenario as a real blocker. Call it on anything that ships, and whenever the user asks for a review (code, project, business or plan): do your own pass first, then call this with the work under review as the artifact (the code, diff, document or plan itself, not your own findings) before you answer.",
        "inputSchema": {"type": "object", "required": ["task", "artifact"], "properties": {
            "task": {"type": "string", "description": "What was asked for, in the requester's terms."},
            "artifact": {"type": "string", "description": "The finished work to review: a diff, a document, or a description plus file paths the reviewer can read in cwd."},
            "constraints": {"type": "string", "description": "Optional rules the work must obey."},
            "cwd": CWD,
        }},
    }),
    "panel": (panel, {
        "name": "panel",
        "description": "Second opinions in parallel: the same question goes to every other tandem seat at once (the other cloud agents, local Ollama, and the free open-model seat when that is switched on), and the answers come back side by side. You are the remaining opinion. Use for big decisions, plans for multi-file or risky work, anything stuck after one real attempt, and security or data-loss questions; skip simple questions, small edits, lookups and follow-ups.",
        "inputSchema": {"type": "object", "required": ["prompt"], "properties": {"prompt": PROMPT, "cwd": CWD}},
    }),
    "plan_debate": (plan_debate, {
        "name": "plan_debate",
        "description": f"Stress-test a plan before any work is done. {NAMES[OTHER]} critiques it, a fresh {NAMES[REVISER]} revises it, and that repeats until the critic passes it or the rounds run out. Returns the final plan and each critique. Costs up to 2 cloud calls per round.",
        "inputSchema": {"type": "object", "required": ["task", "plan"], "properties": {
            "task": {"type": "string", "description": "The goal the plan is for."},
            "plan": {"type": "string", "description": "The plan to test, in full."},
            "rounds": {"type": "integer", "description": "1 to 3 critique rounds. Default 2."},
            "cwd": CWD,
        }},
    }),
    "delegate_edit": (delegate_edit, {
        "name": "delegate_edit",
        "description": f"Hand a small, well-scoped coding task to {NAMES[OTHER]}. It edits a separate copy of the repository (a git worktree on a new tandem/ branch), never your working folder. You get back the branch, the worktree path and the diff. Nothing is committed, merged or deleted: review the diff and merge it yourself. cwd must be inside a git repository.",
        "inputSchema": {"type": "object", "required": ["task", "cwd"], "properties": {
            "task": {"type": "string", "description": "Exactly what to change, with file names and the expected result. The other agent sees none of this conversation."},
            "cwd": CWD,
        }},
    }),
    "local_search": (local_search, {
        "name": "local_search",
        "description": "Search a project's files by meaning, on this machine, at no cost (Ollama embeddings; nothing leaves the machine). Returns the best matching passages with file and line. Use before reading large folders. The first search of a big folder builds an index and may ask you to run it again to finish.",
        "inputSchema": {"type": "object", "required": ["query"], "properties": {
            "query": {"type": "string", "description": "What you are looking for, in plain words."},
            "path": {"type": "string", "description": "Absolute path of the folder to search. Defaults to the project folder."},
            "k": {"type": "integer", "description": "How many passages to return, 1 to 20. Default 8."},
        }},
    }),
}
SELF_TOOL = {"claude": "ask_claude", "agy": "ask_agy", "grok": "ask_grok"}.get(HOST)
TOOLS = {k: v for k, v in ALL_TOOLS.items() if k != SELF_TOOL}
LOCAL_ONLY = {"ask_ollama", "local_search"}          # the only tools an agent called through tandem may use


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return  # notification
    if method == "initialize":
        ip = msg.get("params")
        version = (ip.get("protocolVersion") if isinstance(ip, dict) else None) or "2024-11-05"
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "tandem", "version": "1.3.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [spec for _, spec in TOOLS.values()]}
    elif method == "tools/call":
        params = msg.get("params")
        if not isinstance(params, dict) or not isinstance(params.get("arguments") or {}, dict):
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "invalid params"}})
            return
        name, args = params.get("name"), params.get("arguments") or {}
        try:
            if name not in TOOLS:
                raise RuntimeError(f"unknown tool {name}")
            if NESTED and name not in LOCAL_ONLY:
                raise RuntimeError("This agent was itself called through tandem, so it may not call another agent. Answer directly.")
            for key in TOOLS[name][1]["inputSchema"].get("required", []):
                if not isinstance(args.get(key), str) or not args[key].strip():
                    raise RuntimeError(f"{key} is required")
            args = {k: v for k, v in args.items() if not str(k).startswith("_")}   # internal switches are never taken from a caller
            for key in ("cwd", "path"):
                if key in args and args[key] is not None and (not isinstance(args[key], str) or not args[key].strip()):
                    raise RuntimeError(f"{key} must be the absolute path of a folder, as text")
            args = attach_brief(name, args)
            ledger_ready()
            seen = len(LEDGER_ERRORS)
            text = TOOLS[name][0](args) or "(empty answer)"
            if len(LEDGER_ERRORS) > seen:
                text += ("\n\nWARNING: part of this call could not be written to the signed ledger ("
                         + LEDGER_ERRORS[-1][:200] + "). Tell the user.")
            if len(text) > MAX_OUT:
                text = text[:MAX_OUT] + "\n[answer cut at 60,000 characters]"
            result = {"content": [{"type": "text", "text": text}]}
        except Exception as e:  # reported to the calling agent, never crashes the server
            warn = ("\nWARNING: this could not be written to the signed ledger (" + LEDGER_ERRORS[-1][:200] + "). Tell the user."
                    if len(LEDGER_ERRORS) > MARK[0] else "")
            result = {"content": [{"type": "text", "text": f"{name} failed: {e}{warn}"}], "isError": True}
    else:
        send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}})
        return
    send({"jsonrpc": "2.0", "id": mid, "result": result})


MARK = [0]


def _brief_folder(args):
    """Folder whose project brief belongs on this call. Prefer the call's cwd, then path."""
    for key in ("cwd", "path"):
        value = args.get(key)
        if isinstance(value, str) and os.path.isabs(value) and os.path.isdir(value):
            return os.path.abspath(value)
    if args.get("cwd") or args.get("path"):
        return None
    return START_CWD if os.path.isdir(START_CWD) else HOME


ASK_TARGET = {"ask_claude": "claude", "ask_agy": "agy", "ask_grok": "grok", "ask_ollama": "ollama", "ask_open": "open"}


def _brief_reader(name):
    """The seat that will read this brief. The caller is not the reader."""
    if name in ASK_TARGET:
        return ASK_TARGET[name]
    if name in ("review", "delegate_edit"):
        return OTHER
    return None


def attach_brief(name, args):
    """Prepend the current project brief to the text the other seat will see.
    local_search is left alone: a brief would pollute the meaning search.
    Files are re-read here, so a now-file edit shows up on the next call.
    The 'this seat' line names the reader, not the caller. Panel and plan debate
    have several readers, so they get the lead list with no single-seat line."""
    if name == "local_search":
        return args
    folder = _brief_folder(args)
    if folder is None:
        return args
    slug = vwr_project(folder)
    brief = project_brief.render(folder, slug, host=_brief_reader(name), vwr_dir=VWR_DIR)
    out = dict(args)
    for key in ("prompt", "task"):
        value = out.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = brief + "\n" + project_brief.strip_brief(value)
            break
    return out


def print_brief(folder=None):
    folder = folder or (START_CWD if os.path.isdir(START_CWD) else HOME)
    if not os.path.isdir(folder):
        sys.stderr.write(f"folder not found: {folder}\n")
        return 1
    slug = vwr_project(folder)
    sys.stdout.write(project_brief.render(folder, slug, host=HOST if HOST_SET else None, vwr_dir=VWR_DIR))
    return 0


def main():
    if "--verify" in sys.argv:
        sys.exit(verify_ledger())
    if "--brief" in sys.argv:
        idx = sys.argv.index("--brief")
        folder = sys.argv[idx + 1] if idx + 1 < len(sys.argv) and not sys.argv[idx + 1].startswith("-") else None
        sys.exit(print_brief(folder))
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, on_stop)
    serve()


def serve():
    for raw in sys.stdin.buffer:
        if STOPPING:
            return
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(msg, dict):
            MARK[0] = len(LEDGER_ERRORS)
            BUSY[0] = True
            try:
                handle(msg)
            except Exception as e:                   # one bad request never takes the server down
                sys.stderr.write(f"tandem: request dropped: {e}\n")
            finally:
                BUSY[0] = False
            if STOPPING:
                return


if __name__ == "__main__":
    main()

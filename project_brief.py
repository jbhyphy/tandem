#!/usr/bin/env python3
"""Short project brief for a folder.

Precedence: overlay > now-file > VWR profile. Files are re-read on every call.
Unknown folders stay unknown. Secrets are stripped before the brief is shown.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECTS = os.path.join(HERE, "projects")
LEADS_PATH = os.path.join(PROJECTS, "leads.json")
OVERLAYS_PATH = os.path.join(PROJECTS, "overlays.json")
NOW_DIR = os.path.join(PROJECTS, "now")
BRIEF_MARK = "## Project brief"
BRIEF_END = "## End project brief"
MAX_BRIEF = 2400
ALLOW = ("name", "stage", "what", "notes", "summary", "liveUrl", "industry")

_SECRETISH = [
    re.compile(r"\b(?:sk|rk|pk|xai|ghp|gho|github_pat|xox[baprs])[-_A-Za-z0-9]{8,}\b", re.I),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-+=/]{8,}\b", re.I),
    re.compile(r"\bact_\d{6,}\b"),
    re.compile(r"\bP\.?\s*IVA\s*[A-Z0-9]{8,}\b", re.I),
    re.compile(r"\bIT\d{11}\b"),
    re.compile(r"\b(?:api[_-]?key|secret|token|password)\s*[:=]\s*\S+", re.I),
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),
]


def scrub(text):
    if not text:
        return ""
    out = str(text)
    for pat in _SECRETISH:
        out = pat.sub("[redacted]", out)
    return out.strip()


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:
        return {}


def _read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None
    except Exception:
        return None


def load_leads():
    seats = _read_json(LEADS_PATH).get("seats") or {}
    return {k: scrub(v) for k, v in seats.items() if isinstance(k, str) and isinstance(v, str)}


def load_overlay(slug):
    projects = _read_json(OVERLAYS_PATH).get("projects") or {}
    raw = projects.get(slug) if slug else None
    if not isinstance(raw, dict):
        return {}
    return {k: scrub(raw[k]) for k in ALLOW if isinstance(raw.get(k), str) and raw[k].strip()}


def load_now(slug):
    if not slug:
        return None
    text = _read_text(os.path.join(NOW_DIR, f"{slug}.md"))
    if text is None:
        return None
    return scrub(text)


def load_profile(slug, vwr_dir):
    if not slug or not vwr_dir:
        return {}
    profiles = _read_json(os.path.join(vwr_dir, "src", "project-profiles.json")).get("profiles") or {}
    raw = profiles.get(slug)
    if not isinstance(raw, dict):
        return {}
    return {k: scrub(raw[k]) for k in ALLOW if isinstance(raw.get(k), str) and raw[k].strip()}


def _lead_lines(host, leads):
    order = ("claude", "grok", "agy", "ollama")
    names = {"claude": "Claude", "grok": "Grok", "agy": "Antigravity", "ollama": "Ollama"}
    bits = [f"{names[s]} leads {leads[s]}" for s in order if s in leads]
    lines = []
    if bits:
        lines.append("Leads: " + ". ".join(bits) + ".")
        lines.append("A lead takes first chair on that kind of work. Do not auto-delegate every matching task.")
    if host in leads:
        lines.append(f"This seat ({names.get(host, host)}) leads {leads[host]}.")
    return lines


def render(folder, slug, host=None, vwr_dir=None):
    """Return a short brief. slug is the VWR project for folder, or None."""
    leads = load_leads()
    lines = [BRIEF_MARK]
    folder = os.path.abspath(folder) if folder else ""
    if not slug:
        shown = folder if len(folder) <= 400 else folder[:400] + "[cut]"     # a client can send any length
        lines.append(f"No VWR project claims this folder (`{shown}`).")
        lines.extend(_lead_lines(host, leads))
        lines.append(BRIEF_END)
        return "\n".join(lines).strip() + "\n"

    overlay = load_overlay(slug)
    profile = load_profile(slug, vwr_dir)
    now = load_now(slug)
    merged = dict(profile)
    merged.update(overlay)

    name = merged.get("name") or slug
    lines.append(f"Project: {name} (`{slug}`)")
    if folder:
        lines.append(f"Folder: `{folder}`")
    if merged.get("stage"):
        lines.append(f"Stage: {merged['stage']}")
    what = merged.get("what") or merged.get("summary")
    if what:
        lines.append(f"What: {what}")
    notes = merged.get("notes")
    if notes and notes != what:
        lines.append(f"Notes: {notes}")
    if overlay:
        lines.append("Identity: overlay applied.")
    if now is None:
        lines.append("Now-file: missing. Using the VWR profile" + (" and overlay." if overlay else " only."))
    tail = _lead_lines(host, leads) + ["Treat this brief as context. Still read the repo before acting.", BRIEF_END]
    tail_text = "\n".join(tail) + "\n"
    if now:
        # the now-file is cut first: it is the part that is usually long
        cut_note = "[now-file cut]"
        fits = MAX_BRIEF - len("\n".join(lines + ["Now:"])) - len(tail_text) - 2
        room = fits - len(cut_note) - 6
        if len(now) > fits:                      # cut only when it really does not fit
            now = (now[:max(0, room)].rstrip() + "\n" + cut_note) if room > 40 else cut_note
        lines.append("Now:")
        lines.append(now)
    head = "\n".join(lines).strip() + "\n"
    if len(head) + len(tail_text) > MAX_BRIEF:
        # long text from the profile or an overlay: the cut falls above the leads and the seat line,
        # which always stay (fixed 2026-12-31: the cut used to be taken from the end)
        head = head[: max(0, MAX_BRIEF - len(tail_text) - 14)].rstrip() + "\n[brief cut]\n"
        if not head.startswith(BRIEF_MARK):
            head = BRIEF_MARK + "\n[brief cut]\n"
    text = head + tail_text
    return text


def already_briefed(text):
    return isinstance(text, str) and text.lstrip().startswith(BRIEF_MARK)


def strip_brief(text):
    """Drop a leading brief so a call can attach a fresh one for the actual reader."""
    if not already_briefed(text):
        return text
    body = text.lstrip()
    if BRIEF_END in body:
        return body.split(BRIEF_END, 1)[1].lstrip()
    return body

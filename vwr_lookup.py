#!/usr/bin/env python3
"""Which Verified Work Record project owns a folder.

Kept apart from tandem_mcp.py on purpose: importing this file does nothing. It reads no settings
at import, creates no folders and never exits, so the session brief can use it when the server's
own start-up checks would stop (a missing scratch disk, a malformed timeout setting).
"""
import json
import os
import re


def local_vwr_dir(here, home):
    """Where the Verified Work Record checkout is: the environment first, then tandem.local.json
    beside the scripts, then the usual place. A settings file that cannot be read is skipped here;
    the server is the one that refuses to start over it."""
    val = (os.environ.get("TANDEM_VWR_DIR") or "").strip()
    if val:
        return val
    try:
        with open(os.path.join(here, "tandem.local.json"), encoding="utf-8") as f:
            data = json.load(f)
        val = data.get("TANDEM_VWR_DIR") if isinstance(data, dict) else None
        if isinstance(val, str) and val.strip():
            return val.strip()
    except Exception:
        pass
    return os.path.join(home, ".vwr", "app")


def shortcuts(home):
    """Links in ~/code that point at real folders elsewhere (say, on an external drive): real path -> link."""
    out, base = {}, os.path.join(home, "code")
    try:
        for name in os.listdir(base):
            link = os.path.join(base, name)
            if os.path.islink(link):
                out[os.path.realpath(link)] = link
    except Exception:
        pass
    return out


def forms(path, home):
    """Every name one folder goes by: as typed, as it really is on disk, and through a ~/code link.
    VWR may know a project by its ~/code link or by its real path."""
    out = [os.path.abspath(path)]
    try:
        real = os.path.realpath(path)
        if real not in out:
            out.append(real)
        for target, link in shortcuts(home).items():
            if real == target or real.startswith(target + os.sep):
                alias = link + real[len(target):]
                if alias not in out:
                    out.append(alias)
    except Exception:
        pass
    return out


def vwr_project(folder, vwr_dir, home):
    """The VWR project slug that owns this folder, read from VWR's own project list.
    None when no project claims it: unknown is reported as unknown, never guessed.
    A project list that is not in the expected shape is read as far as it makes sense."""
    try:
        with open(os.path.join(vwr_dir, "profile.json"), encoding="utf-8") as f:
            projects = json.load(f)["projects"]
    except Exception:
        return None
    if not isinstance(projects, list) or not isinstance(folder, str) or not folder:
        return None
    by_path, by_code, catch_all = {}, {}, None
    home_code = re.sub(r"[^A-Za-z0-9]", "-", home)
    for pr in projects:
        if not isinstance(pr, dict):
            continue
        slug = pr.get("slug")
        if not slug or not isinstance(slug, str):
            continue
        if pr.get("outOfScope"):          # not a project; only the home-folder catch-all is used, below
            if pr.get("dir") == home_code:
                catch_all = slug
            continue
        d0 = pr.get("dir") or ""
        dirs = []
        if pr.get("codeDir"):
            dirs.append(pr.get("codeDir"))
        for key in ("codeDirs", "extraDirs"):
            more = pr.get(key)
            for extra in (more if isinstance(more, list) else []):
                if extra:
                    dirs.append(extra)
        if not (pr.get("sessionFile") and str(d0).endswith(".jsonl")):
            dirs.append(d0)
        for d in dirs:
            if not d or not isinstance(d, str):
                continue
            if d.startswith("/"):
                # the root, however it is written ("/", "//", "/.", "//.."), would claim every folder.
                # normpath keeps exactly two leading slashes, so they are collapsed first.
                if os.path.normpath("/" + d.lstrip("/")) == "/" or not d.rstrip("/"):
                    continue
                for f in forms(d.rstrip("/"), home):
                    if f.strip("/"):               # a link to the root (/Volumes/Macintosh HD) is the root too
                        by_path.setdefault(f, slug)
            elif d.rstrip("/") and d.rstrip("/") != "-":   # "-" is the root in VWR's encoded form
                by_code.setdefault(d.rstrip("/"), slug)
    for start in forms(folder, home):
        path = start
        while True:
            if path in by_path:
                return by_path[path]
            if re.sub(r"[^A-Za-z0-9]", "-", path) in by_code:
                return by_code[re.sub(r"[^A-Za-z0-9]", "-", path)]
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent
    if catch_all and home in forms(folder, home):
        return catch_all                  # work done from the home folder itself, as VWR files it
    return None

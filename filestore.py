"""Save files Claude created, exactly as written, plus one note per file.
  raw/files/<folder>/<version>/<name>   original versions, each in its own folder and under the file's own name: written
                                        once, read-only, never scrubbed. <version> is <stamp>-<chat>, or the chat message id
                                        for a file you attached. <folder> is the name with dots made dashes (fan.py ->
                                        fan-py); a folder that holds another file already gets -2, -3, ...
  files/derived/<folder>/<name>         the changed copy, with changes.json, made by filechanges.py
  files/<name>.md                       a note ABOUT the file, type: file-note, linking to the saved originals and the chats
Everything under raw/files and files/derived is a file, never a vault note, .md files too. Dry run unless --write."""
import glob
import hashlib
import json
import os
import re
import sys
import threading
import zipfile
from datetime import datetime
from pathlib import Path

import agent
from scrub import scrub

VAULT = agent.VAULT
FILES = VAULT / "files"
ORIG = VAULT / "raw" / "files"
DER = FILES / "derived"
HEREDOC = re.compile(r"cat\s+>\s*(\S+)\s*<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)\n\2[ \t]*(?:\n|$)", re.S)
NAME = re.compile(r"[\w.-]{1,80}\.([A-Za-z0-9]{1,6})$")


def good_name(path):
    base = str(path).strip().strip("'\"").replace("\\", "/").split("/")[-1]
    return base if NAME.match(base) else None


def folder_name(name):
    return name.replace(".", "-")


def _name_in(d):
    """The name of the file a folder under raw/files keeps: the name of the file in its version folders."""
    for v in sorted(d.iterdir()) if d.is_dir() else []:
        if v.is_dir():
            for f in sorted(v.iterdir()):
                if f.is_file():
                    return f.name
    return None


def name_of(folder):
    """The file name kept in raw/files/<folder> (also the name of the changed copy in files/derived/<folder>)."""
    ensure_layout()
    return _name_in(ORIG / folder)


def orig_dir(name, make=False):
    """raw/files/<folder> for this file name, or None if it has none yet. make: create it if needed; when the folder
    already holds another file, the next free one (-2, -3, ...) is used and that is logged."""
    ensure_layout()
    base, n = folder_name(name), 1
    while True:
        d = ORIG / (base if n == 1 else f"{base}-{n}")
        have = _name_in(d)
        if have == name:
            return d
        if have is None and not (d.is_dir() and any(d.iterdir())):
            if not make:
                return None
            d.mkdir(parents=True, exist_ok=True)
            if n > 1:
                agent.log(f"saved files: {base} already holds {name_of(base)}, so {name} is saved in {d.name}")
            return d
        n += 1


def der_dir(name):
    """files/derived/<folder> for this file name (same folder name as its originals), or None if it has no originals."""
    d = orig_dir(name)
    return DER / d.name if d else None


def versions(name, d=None):
    """The saved originals of a file, oldest first: raw/files/<folder>/<version>/<name>."""
    d = d or orig_dir(name)
    return sorted((p for p in d.glob("*/*") if p.is_file()), key=lambda p: p.parent.name) if d and d.is_dir() else []


def names():
    """Every file name that has saved originals."""
    ensure_layout()
    folders = [d for d in ORIG.iterdir() if d.is_dir() and "." not in d.name] if ORIG.is_dir() else []   # a dot: an old folder left as it was
    return sorted(n for n in (_name_in(d) for d in folders) if n)


def from_block(b):
    """Yield (filename, text) for each file a tool_use block wrote."""
    if b.get("type") != "tool_use":
        return
    i = b.get("input") or {}
    if isinstance(i.get("command"), str):
        for path, _, body in HEREDOC.findall(i["command"]):
            n = good_name(path)
            if n:
                yield n, body + "\n"
    path = i.get("file_path") or i.get("path")
    text = i.get("content") if isinstance(i.get("content"), str) else i.get("file_text")
    if path and isinstance(text, str):
        n = good_name(path)
        if n:
            yield n, text


def collect():
    found = {}
    for z in sorted(glob.glob(str(agent.STATE / "*" / "*.zip"))):
        try:
            zf = zipfile.ZipFile(z)
            names = [n for n in zf.namelist() if n.endswith("conversations.json")]
            if not names:
                continue
            convs = json.loads(zf.read(names[0]))
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            agent.log(f"files: could not read {Path(z).name} for saved files ({type(e).__name__}: {str(e)[:150]})")
            continue
        for c in convs:
            for m in c.get("chat_messages", []):
                when = str(m.get("created_at") or c.get("created_at") or "")
                for b in m.get("content") or []:
                    if isinstance(b, dict):
                        for name, text in from_block(b):
                            found.setdefault(name, {})[(when, text)] = str(c.get("uuid", ""))[:8]
    return found


def raw_chats():
    return {p.stem: p.read_text(encoding="utf-8", errors="replace").lower()
            for p in (VAULT / "raw" / "conversations").glob("*.md")}


def stem_for(short, raws):
    return next((s for s in raws if short and s.endswith(short)), None)


def _date(p):
    v = p.parent.name
    return f"{v[:4]}-{v[4:6]}-{v[6:8]}"


def write_note(name, raws=None):
    vers = versions(name)
    if not vers:
        return
    raws = raws if raws is not None else raw_chats()
    made, links = set(), []
    der = der_dir(name)
    for p in vers:
        st = stem_for(p.parent.name.split("-", 1)[-1], raws)
        if st:
            made.add(st)
            links.append(f"- [[raw/conversations/{st}]] ({_date(p)})")
    low = name.lower()
    said = [s for s, t in raws.items() if low in t and s not in made][:20]
    cj = der / "changes.json"
    ch = json.loads(cj.read_text()) if cj.exists() else {}
    applied, unapplied = ch.get("applied", []), ch.get("unapplied", [])
    text = vers[-1].read_text(encoding="utf-8", errors="replace")
    first = next((l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#!")), "")
    body = (f"---\ntype: file-note\ntitle: {json.dumps('Notes about ' + name)}\nconfidence: high\nfilename: {json.dumps(name)}\n"
            f"versions: {len(vers)}\nupdated: {datetime.now():%Y-%m-%d}\n---\n# Notes about {name}\n\n"
            f"The file itself (read-only, {len(text)} characters, latest of {len(vers)} version(s)): "
            f"[[{vers[-1].relative_to(VAULT).as_posix()}]]\nStarts with: `{first[:100]}`\n")
    if len(vers) > 1:
        body += "\nEarlier versions: " + ", ".join(f"[[{p.relative_to(VAULT).as_posix()}]]" for p in vers[:-1]) + "\n"
    if (der / name).exists():
        body += f"Latest derived copy: `files/derived/{der.name}/{name}` ({len(applied)} change(s) applied).\n"
    if applied:
        body += "\n## Changes made to the derived copy\n" + "\n".join(
            f"- [{c['confidence']} confidence] {c['what']} - \"{c['quote'][:120]}\" ({c['at'][:10]})" for c in applied) + "\n"
    if unapplied:
        body += "\n## Changes found but not applied (need a manual look)\n" + "\n".join(
            f"- {c['what']} - {c['why']}" for c in unapplied) + "\n"
    if ch.get("skipped"):
        body += "\n## Skipped by you\n" + "\n".join(f"- {c['what']} ({c['at'][:10]})" for c in ch["skipped"]) + "\n"
    body += "\n## Created or changed in\n" + ("\n".join(links) or "- (chat note not found)") + "\n"
    if said:
        body += "\n## Mentioned in\n" + "\n".join(f"- [[raw/conversations/{s}]]" for s in said) + "\n"
    FILES.mkdir(parents=True, exist_ok=True)
    (FILES / f"{name}.md").write_text(scrub(body)[0], encoding="utf-8")


_LAYOUT = {"done": False, "busy": False}
_LAYOUT_LOCK = threading.RLock()


def ensure_layout():
    """Once per process: move saved files from the old layout (raw/files/<name>/<version>.<ext>, the folder named
    exactly like the file) to the new one. A lock file makes sure only one service moves them; the others wait."""
    if _LAYOUT["done"]:
        return
    with _LAYOUT_LOCK:
        if _LAYOUT["done"] or _LAYOUT["busy"]:   # busy: called again from inside the move itself
            return
        _LAYOUT["busy"] = True
        try:
            import fcntl
            agent.STATE.mkdir(parents=True, exist_ok=True)
            with open(agent.STATE / "saved_files_layout.lock", "w") as lk:
                fcntl.flock(lk, fcntl.LOCK_EX)
                _move_layout()
            _LAYOUT["done"] = True
        except Exception as e:
            agent.log(f"saved files: the move to the new folders failed ({type(e).__name__}: {str(e)[:150]}); it is tried again next time")
        finally:
            _LAYOUT["busy"] = False


def _version_of(old, name):
    """The version folder for an old original's file name: <stamp>-<chat>.<ext> or <message id>.<ext>, and .md.txt for an
    attached .md file. None if the name does not end the way the app saved it."""
    ext = Path(name).suffix
    for tail in ((ext + ".txt", ext) if ext.lower() == ".md" else (ext,)):
        if old.endswith(tail) and len(old) > len(tail):
            return old[:len(old) - len(tail)] if tail else old
    return None


def _move_layout():
    if not ORIG.is_dir():
        return
    moved, names_moved = {}, []
    for od in sorted(ORIG.iterdir()):
        if not od.is_dir():
            continue
        loose = sorted(f for f in od.iterdir() if f.is_file())
        dotted = "." in od.name
        if not loose and (not dotted or not any(od.iterdir())):
            continue   # already in the new layout (or an empty folder: nothing to move)
        name = od.name
        if dotted:
            sub = next((c for c in sorted(od.iterdir()) if c.is_dir()), None)
            if sub:
                agent.log(f"saved files: left raw/files/{od.name} as it is: it holds a folder ({sub.name}), which a saved "
                          f"file's folder never has. Nothing in it was moved; look at it by hand.")
                continue
        odd = f"left raw/files/{od.name} as it is: it holds {{}}, which is not how the app names a saved version of {name}. Nothing in it was moved; look at it by hand."
        bad = next((f.name for f in loose if not _version_of(f.name, name)), None)
        if bad:
            agent.log("saved files: " + odd.format(bad))
            continue
        d = orig_dir(name, make=True) if dotted else od
        n = 0
        for f in loose:
            target = d / _version_of(f.name, name) / name
            if target.exists():
                agent.log(f"saved files: left raw/files/{od.name}/{f.name} where it is: "
                          f"{target.relative_to(VAULT).as_posix()} already exists. Look at both by hand.")
                continue
            if target.parent == f:   # a name with no extension, moved in place: the version folder takes the file's own name
                f = f.rename(f.with_name(f".{f.name}.moving"))
            target.parent.mkdir(parents=True, exist_ok=True)
            f.rename(target)
            moved[f.relative_to(VAULT).as_posix()] = target.relative_to(VAULT).as_posix()
            n += 1
        if dotted and not any(od.iterdir()):
            od.rmdir()
        agent.log(f"saved files: moved raw/files/{od.name} to raw/files/{d.name} ({n} version{'' if n == 1 else 's'})")
        names_moved.append(name)
        old_der = DER / od.name
        if old_der.is_dir() and old_der != DER / d.name:
            new_der = DER / d.name
            if new_der.exists():
                agent.log(f"saved files: left files/derived/{od.name} as it is: files/derived/{d.name} already exists. "
                          f"Look at both by hand.")
            else:
                old_der.rename(new_der)
                agent.log(f"saved files: moved files/derived/{od.name} to files/derived/{d.name}")
                moved[f"files/derived/{od.name}/{name}"] = f"files/derived/{d.name}/{name}"
        cj = DER / d.name / "changes.json"
        if cj.exists():   # the change log names the original it was made from: the version folder now
            st = json.loads(cj.read_text())
            v = _version_of(str(st.get("base", "")), name)
            if v and (d / v / name).exists():
                st["base"] = v
                cj.write_text(json.dumps(st, indent=1, ensure_ascii=False))
    if moved:
        _replace_paths(moved)
    raws = raw_chats() if names_moved else None
    for name in names_moved:
        if (FILES / f"{name}.md").exists():
            write_note(name, raws)


def _replace_paths(moved):
    """The old paths, exactly, in every vault note and in the files attached to chat messages."""
    olds = sorted(moved, key=len, reverse=True)
    notes = chats = 0
    for p in VAULT.rglob("*.md"):
        rel = p.relative_to(VAULT).as_posix()
        if not p.is_file() or rel.startswith(("raw/files/", "files/derived/", ".git/")):
            continue
        t = p.read_text(encoding="utf-8", errors="replace")
        new = t
        for o in olds:
            new = new.replace(o, moved[o])
        if new != t:
            p.write_text(new, encoding="utf-8")
            notes += 1
    for p in sorted((agent.STATE / "chat").glob("*.json")):
        try:
            m = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        hit = False
        for f in (m.get("files") or []) if isinstance(m, dict) else []:
            if isinstance(f, dict) and f.get("vault") in moved:
                f["vault"] = moved[f["vault"]]
                hit = True
        if hit:
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(m, indent=1, ensure_ascii=False))
            tmp.replace(p)
            chats += 1
    agent.log(f"saved files: replaced the old paths in {notes} notes and {chats} chat messages")


def main(write):
    found, raws = collect(), raw_chats()
    for name in sorted(found):
        have = {hashlib.sha1(p.read_bytes()).hexdigest() for p in versions(name)}
        added = 0
        for (when, text), short in sorted(found[name].items()):
            h = hashlib.sha1(text.encode()).hexdigest()
            if h in have:
                continue
            have.add(h)
            added += 1
            if not write:
                continue
            d = orig_dir(name, make=True)
            stamp = re.sub(r"\D", "", when)[:14] or "00000000000000"
            path = d / f"{stamp}-{short}" / name
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                os.chmod(path, 0o444)
            cj = DER / d.name / "changes.json"
            if cj.exists():  # a newer original replaces the old change log
                cj.rename(cj.with_name(f"changes.{datetime.now():%Y%m%d%H%M%S}.json"))
                (DER / d.name / name).unlink(missing_ok=True)
        print(f"{name}: {added} new version(s)")
        if write:
            write_note(name, raws)
    print("done" if write else "dry run, nothing written")


def migrate():
    """Notes written before files were told apart from notes about them were labeled type: file; relabel them."""
    for name in names():
        note = FILES / f"{name}.md"
        if note.exists() and "\ntype: file\n" in note.read_text(encoding="utf-8", errors="replace")[:300]:
            write_note(name)


def auto():
    """Run main(write=True) only when the set of export zips has changed since last time."""
    migrate()
    sig = sorted(f"{z}:{os.path.getsize(z)}" for z in glob.glob(str(agent.STATE / "*" / "*.zip")))
    mark = agent.STATE / "filestore_seen.json"
    try:
        if json.loads(mark.read_text()) == sig:
            return
    except (OSError, ValueError):
        pass
    main(True)
    mark.write_text(json.dumps(sig))


if __name__ == "__main__":
    main("--write" in sys.argv)

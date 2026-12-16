"""Skills: written procedures the person keeps for tasks that come up again. The person calls one by typing /<name> (and
their request after it) in any chat, web or terminal; the Assistant then gets the skill's text with the request and
follows it (call()). It never picks a skill itself.

One file per skill in STATE/skills, <name>.md, in the same form as a memory (memory.py): name, description, ---, text.
The Assistant writes drafts only (STATE/skills/drafts), with skill_draft, skill_draft_add and skill_draft_edit; a draft
named like an existing skill is a new version of it. A draft is used only after the person approves it, on the Assistant
page or with /skills approve in the CLI. The person's own skills, written on the page, are saved at once.

The rules are the code's: the memory name rules, a name that is not a CLI command or fix, a one-line description, text up
to the Tuning limit skills.chars, and nothing scrub.py takes for a secret. Wording approved 2026-12-16."""
import os
import re
import threading

import agent
import memory

DIR = agent.STATE / "skills"
DRAFTS = DIR / "drafts"
_LOCK = threading.Lock()
# the CLI's commands (cli/vault.py HELP) and the chat's /fix: a skill named like one would make /name ambiguous
RESERVED = {"help", "chats", "new", "switch", "stop", "todo", "allow", "memory", "skills", "limit", "thinking-show", "theme",
            "server", "quit", "exit", "fix"}
CALL = re.compile(r"^/([a-z0-9]+(?:-[a-z0-9]+)*)(?:\s+(.*))?$", re.DOTALL)   # /name, then the request

SECTION = (
    "SKILLS: a skill is a written procedure the person keeps for a task that comes up again. The person calls one by "
    "typing /<name>; you then get its text with their request, and you follow it step by step. You never pick a skill "
    "yourself. After a long task that could come up again, you may offer in your answer to write it down as a skill; "
    'write one only when the person says yes. To write one: skill_draft {"name":"<lowercase-with-dashes>","description":'
    '"<one line: what it does>","text":"<the first steps, at most {CALL_CHARS} characters>"} starts a draft; '
    'skill_draft_add {"name":"<name>","text":"<the next piece>"} adds the next piece to its end, one piece per call; '
    'skill_draft_edit {"name":"<name>","old":"<exact text from the draft>","new":"<replacement>"} fixes a piece; '
    'skill_open {"name":"<name>"} reads a skill, or your draft of it. A draft named like an existing skill is a new '
    "version of it. A draft is not used until the person approves it: when it is written, say in your answer that it "
    "waits for their approval on the Assistant page or with /skills in the CLI. Write the steps so another model could "
    "follow them: one step per line, with the exact commands, paths and checks.")
HP_REFUSED = "The Helper cannot write skills: if the person wants one, say so in your answer."


def limit():
    import tuning
    return int(tuning.get("skills.chars"))


def _read(folder):
    out = []
    for p in sorted(folder.glob("*.md")) if folder.exists() else []:
        try:
            s = memory._parse(p.read_text(encoding="utf-8"))
        except OSError:
            continue
        if s and s["name"] == p.stem:
            out.append(s)
    return out


def listing():
    """The approved skills: [{"name", "description", "text"}]."""
    return _read(DIR)


def drafts():
    """The Assistant's drafts waiting for approval, each with "new_version": true when it would replace a skill."""
    names = {s["name"] for s in listing()}
    return [dict(d, new_version=d["name"] in names) for d in _read(DRAFTS)]


def _find(rows, name):
    return next((s for s in rows if s["name"] == name), None)


def _names():
    rows = listing()
    return ("The skills are: " + ", ".join(s["name"] for s in rows) + ".") if rows else "There are no skills yet."


def _check(name, description, text):
    if not isinstance(name, str) or len(name) > memory.NAME_MAX or not memory.NAME.match(name):
        raise ValueError("name must be lowercase letters, digits and dashes, at most 40 characters, like update-proxmox.")
    if name in RESERVED:
        raise ValueError(f"{name} is the name of a CLI command or of /fix: choose another name.")
    if not isinstance(description, str) or not description.strip() or "\n" in description.strip() \
            or len(description.strip()) > memory.DESC_MAX:
        raise ValueError("description must be one line of at most 120 characters.")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text is empty: write the steps of the skill.")
    lim = limit()
    if len(text) > lim:
        raise ValueError(f"A skill can be at most {lim:,} characters; this draft would be {len(text):,}. Split the "
                         "procedure into two skills.")
    from scrub import scrub
    if scrub(text)[0] != text or scrub(description)[0] != description:
        raise ValueError("The text looks like it holds a password, key or token: skills never hold secrets. Leave that "
                         "out and write the rest.")


def _write(folder, name, description, text):
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{name}.md"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(f"name: {name}\ndescription: {description.strip()}\n---\n{text}", encoding="utf-8")
    os.replace(tmp, p)


# ---------- the Assistant's drafts ----------
def draft_start(name, description, text):
    name = str(name or "").strip()
    with _LOCK:
        _check(name, description, text)
        if (DRAFTS / f"{name}.md").exists():
            raise ValueError(f"There is already a draft of skill {name}: add to it with skill_draft_add or fix it with "
                             "skill_draft_edit.")
        _write(DRAFTS, name, description, text)
    return f"Started the draft of skill {name} ({len(text):,} characters)."


def _draft(name):
    d = _find(_read(DRAFTS), name)
    if not d:
        raise ValueError(f"There is no draft of skill {name}: start one with skill_draft.")
    return d


def draft_add(name, text):
    name = str(name or "").strip()
    with _LOCK:
        d = _draft(name)
        new = d["text"] + ("" if d["text"].endswith("\n") else "\n") + str(text or "")
        if not str(text or "").strip():
            raise ValueError("text is empty: write the steps of the skill.")
        _check(name, d["description"], new)
        _write(DRAFTS, name, d["description"], new)
    return f"Added to the draft of skill {name} (now {len(new):,} characters)."


def draft_edit(name, old, new):
    name = str(name or "").strip()
    with _LOCK:
        d = _draft(name)
        old, new = str(old or ""), str(new if new is not None else "")
        n = d["text"].count(old) if old else 0
        if n == 0:
            raise ValueError(f"old is not in the draft of skill {name}: open it and copy the text exactly.")
        if n > 1:
            raise ValueError(f"old is in the draft of skill {name} {n} times: copy more of the text around it, so it is "
                             "there once.")
        text = d["text"].replace(old, new, 1)
        _check(name, d["description"], text)
        _write(DRAFTS, name, d["description"], text)
    return f"Changed the draft of skill {name}."


def draft_of(name):
    return _find(_read(DRAFTS), str(name or "").strip())


def open_text(name):
    """skill_open: a skill, and the Assistant's draft of it if there is one."""
    name = str(name or "").strip()
    s, d = _find(listing(), name), draft_of(name)
    if not s and not d:
        raise ValueError(f"There is no skill or draft named {name}. {_names()}")
    out = []
    if s:
        out.append(f"SKILL {s['name']}: {s['description']}\n{s['text']}")
    if d:
        out.append(f"YOUR DRAFT of {d['name']} (waiting for the person's approval): {d['description']}\n{d['text']}")
    return "\n\n".join(out)


# ---------- the person's ----------
def save(name, description, text):
    name = str(name or "").strip()
    with _LOCK:
        _check(name, description, text)
        if (DIR / f"{name}.md").exists():
            raise ValueError(f"There is already a skill named {name}: change it with Edit.")
        _write(DIR, name, description, text)
    return f"Saved skill {name}."


def replace(old_name, name, description, text):
    old_name, name = str(old_name or "").strip(), str(name or "").strip()
    with _LOCK:
        if not _find(listing(), old_name):
            raise ValueError(f"There is no skill named {old_name}.")
        _check(name, description, text)
        if name != old_name and (DIR / f"{name}.md").exists():
            raise ValueError(f"There is already a skill named {name}: change it with Edit.")
        _write(DIR, name, description, text)
        if name != old_name:
            (DIR / f"{old_name}.md").unlink(missing_ok=True)
    return f"Changed skill {name}."


def delete(name):
    name = str(name or "").strip()
    with _LOCK:
        if not _find(listing(), name):
            raise ValueError(f"There is no skill named {name}.")
        (DIR / f"{name}.md").unlink(missing_ok=True)
    return f"Removed skill {name}."


def approve(name):
    name = str(name or "").strip()
    with _LOCK:
        d = _find(_read(DRAFTS), name)
        if not d:
            raise ValueError(f"There is no draft of skill {name}.")
        _write(DIR, name, d["description"], d["text"])
        (DRAFTS / f"{name}.md").unlink(missing_ok=True)
    return f"Approved skill {name}: /{name} now works."


def discard(name):
    name = str(name or "").strip()
    with _LOCK:
        if not (DRAFTS / f"{name}.md").exists():
            raise ValueError(f"There is no draft of skill {name}.")
        (DRAFTS / f"{name}.md").unlink(missing_ok=True)
    return f"Discarded the draft of skill {name}."


# ---------- calling one ----------
def called(text):
    """A message that starts with /name: -> the skill it calls ({"name", "description", "text", "request"}), or None for
    an ordinary message (no /name at its start, or /fix). An unknown name, or one that is only a draft, is refused."""
    m = CALL.match(str(text or "").strip())
    if not m or m.group(1) == "fix":
        return None
    name = m.group(1)
    s = _find(listing(), name)
    if s:
        return dict(s, request=(m.group(2) or "").strip())
    if draft_of(name):
        raise ValueError(f"The skill {name} is a draft waiting for your approval: approve it first.")
    rows = listing()
    if rows:
        raise ValueError(f"There is no skill named {name}. Your skills: {', '.join(s['name'] for s in rows)}.")
    raise ValueError(f"There is no skill named {name}, and there are no skills yet.")


def content(skill):
    """What the Assistant gets in place of /name request: the skill's text and the person's request."""
    return (f"The person called the skill {skill['name']}. Follow it step by step.\nSKILL {skill['name']}: "
            f"{skill['description']}\n{skill['text']}\n\nTHE PERSON'S REQUEST: {skill.get('request') or '(nothing more)'}")

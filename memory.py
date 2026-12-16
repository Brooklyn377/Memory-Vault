"""The Assistant's memories: short notes for itself that last across all chats, web and terminal (facts about the person,
their preferences and corrections, facts about their machines). One file per memory in STATE/memory, <name>.md:

    name: <name>
    description: <one line>
    ---
    <text>

Every Assistant prompt lists them, one line each ({MEMORIES}, filled per call by fill()); memory_open reads one in full.
The Assistant saves, changes and removes them with its tools; each change is recorded on the message and shown under its
answer by the code (ui_chat), never left to the model. The person sees and changes them on the Assistant page and with
/memory in the CLI. The Helper, when it answers a chat, sees the list and opens memories but changes none: its prompt's
MEMORY section is swapped for HP_SECTION by fill("hp").

The rules are the code's, the same for the Assistant and the person: a name of lowercase letters, digits and dashes (at
most 40), a one-line description (at most 120), text up to the Tuning limit memory.chars, and nothing that scrub.py takes
for a password, key or token. Wording approved 2026-12-16."""
import os
import re
import threading

import agent

DIR = agent.STATE / "memory"
_LOCK = threading.Lock()
NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
NAME_MAX, DESC_MAX = 40, 120

# The section of the Assistant's prompts (ui_chat.ASSIST_SYS and TERM_SYS); the list follows it.
PA_SECTION = (
    "MEMORY: you keep short notes for yourself that last across all chats, web and terminal: facts about the person, "
    "their preferences and corrections, and facts about their machines and homelab. The list below gives each one's name "
    'and description; memory_open {"name":"<name>"} reads one in full. Open the ones that matter before you start a task. '
    "When you learn something that will still matter in later chats (the person corrects you, states a preference, or you "
    'find a lasting fact about a machine), save it: memory_save {"name":"<lowercase-with-dashes>","description":"<one '
    'line: what it is about>","text":"<the fact, at most {CALL_CHARS} characters>"}. Check the list first: if a memory on '
    'that subject exists, change it with memory_edit {"name":"<name>","old":"<exact text from it>","new":"<replacement>"} '
    'instead of saving another. memory_delete {"name":"<name>","why":"<one sentence>"} removes one that is wrong or no '
    "longer true. Never save passwords, keys or tokens, or anything that only matters in this chat. Every change is shown "
    "to the person under your answer.")
LIST = "\nYOUR MEMORIES:\n{MEMORIES}"
# The Helper's, in place of PA_SECTION when it answers a chat.
HP_SECTION = (
    "MEMORY: facts about the person, their preferences and their machines, kept by the Assistant across all chats. The "
    'list below gives each one\'s name and description; memory_open {"name":"<name>"} reads one in full. Open the ones '
    "that matter before you answer. You cannot change them: if one is wrong, say so in your answer.")
HP_REFUSED = "The Helper cannot change memories: if one is wrong, say so in your answer."


def limit():
    import tuning
    return int(tuning.get("memory.chars"))


def _path(name):
    return DIR / f"{name}.md"


def _parse(text):
    head, sep, body = text.partition("\n---\n")
    if not sep:
        return None
    d = {}
    for line in head.splitlines():
        k, _, v = line.partition(":")
        d[k.strip()] = v.strip()
    return {"name": d.get("name", ""), "description": d.get("description", ""), "text": body}


def listing():
    """Every memory, by name: [{"name", "description", "text"}]."""
    out = []
    for p in sorted(DIR.glob("*.md")) if DIR.exists() else []:
        try:
            m = _parse(p.read_text(encoding="utf-8"))
        except OSError:
            continue
        if m and m["name"] == p.stem:
            out.append(m)
    return out


def get(name):
    name = str(name or "").strip()
    m = next((x for x in listing() if x["name"] == name), None)
    if not m:
        raise ValueError(f"There is no memory {name}. The list in your instructions shows them all.")
    return m


def _check(name, description, text):
    if not isinstance(name, str) or len(name) > NAME_MAX or not NAME.match(name):
        raise ValueError("name must be lowercase letters, digits and dashes, at most 40 characters, like ssh-hosts.")
    if not isinstance(description, str) or not description.strip() or "\n" in description.strip() \
            or len(description.strip()) > DESC_MAX:
        raise ValueError("description must be one line of at most 120 characters.")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text is empty: write the fact to remember.")
    lim = limit()
    if len(text) > lim:
        raise ValueError(f"A memory can be at most {lim:,} characters; this one would be {len(text):,}. Split it into two "
                         "memories on narrower subjects.")
    from scrub import scrub
    if scrub(text)[0] != text or scrub(description)[0] != description:   # scrub -> (redacted text, counts)
        raise ValueError("The text looks like it holds a password, key or token: memories never hold secrets. Leave that "
                         "out and save the rest.")


def _write(name, description, text):
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = _path(name).with_suffix(".tmp")
    tmp.write_text(f"name: {name}\ndescription: {description.strip()}\n---\n{text}", encoding="utf-8")
    os.replace(tmp, _path(name))


def save(name, description, text):
    """A new memory. An existing name is refused: it is changed with edit, never overwritten."""
    name = str(name or "").strip()
    with _LOCK:
        _check(name, description, text)
        if _path(name).exists():
            raise ValueError(f"There is already a memory named {name}: open it with memory_open and change it with "
                             "memory_edit.")
        _write(name, description, text)
    return f"Saved memory {name}."


def edit(name, old, new):
    """Changes one piece of a memory's text: old must be in it exactly once."""
    name = str(name or "").strip()
    with _LOCK:
        m = get(name)
        old, new = str(old or ""), str(new if new is not None else "")
        n = m["text"].count(old) if old else 0
        if n == 0:
            raise ValueError(f"old is not in memory {name}: open it and copy the text exactly.")
        if n > 1:
            raise ValueError(f"old is in memory {name} {n} times: copy more of the text around it, so it is there once.")
        text = m["text"].replace(old, new, 1)
        _check(name, m["description"], text)
        _write(name, m["description"], text)
    return f"Changed memory {name}."


def replace(old_name, name, description, text):
    """The person's edit on the Assistant page: name, description and text at once (a new name renames it)."""
    old_name, name = str(old_name or "").strip(), str(name or "").strip()
    with _LOCK:
        get(old_name)
        _check(name, description, text)
        if name != old_name and _path(name).exists():
            raise ValueError(f"There is already a memory named {name}: open it with memory_open and change it with "
                             "memory_edit.")
        _write(name, description, text)
        if name != old_name:
            _path(old_name).unlink(missing_ok=True)
    return f"Changed memory {name}."


def delete(name):
    name = str(name or "").strip()
    with _LOCK:
        get(name)
        _path(name).unlink(missing_ok=True)
    return f"Removed memory {name}."


def index():
    """The list in the prompt: one line per memory."""
    rows = listing()
    return "\n".join(f"- {m['name']}: {m['description']}" for m in rows) if rows else "(none yet)"


def fill(who="pa"):
    """The placeholders of a prompt with the MEMORY section. who "hp": the Helper's read-only section in its place."""
    d = {PA_SECTION: HP_SECTION} if who == "hp" else {}
    d["{MEMORIES}"] = index()
    return d

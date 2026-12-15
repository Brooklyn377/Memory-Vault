# Memory agent

> **Work in progress.** This project is under active development. Things may break, features may change or be removed
> between updates, and settings or saved data may need to be redone. Keep backups of anything you care about (your vault
> and the agent's state folder), and read what an update changes before you apply it. Use it at your own risk.

A documentation agent that runs on your own hardware. It reads exported chats, writes a markdown vault of
summaries, timelines and notes, and checks every fact against a quote from the chat before anything is written.
The models run locally through llama.cpp. Everything is in one Proxmox container with a web page.

## Requirements
- A Proxmox VE 8 host (x86_64) with internet access. CPUs without AVX work; llama.cpp is built for the CPU it runs on.
- Memory and disk for the models you pick. The installer's defaults, 24 GB of memory and 80 GB of disk, are an
  estimate for the original three models (a 9B sweeper, gpt-oss-20b as reviewer, a 24B curator that takes its turn
  when the other two have nothing to do). The test install (`--small`) defaults to 6 GB and 16 GB, mostly for building
  llama.cpp. Size the container for the models you choose.
- Models are not included; the installer downloads the ones you choose.

## Install
In the Proxmox host shell, as root:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/install.sh)"
```

It starts with a menu: **Default Install** takes every default (DHCP and the default models), **Advanced Install**
asks for the container ID, storage, cores, memory, disk, network and DNS server, and which models to download, one dialog box
each. Every question has a default; press Enter to take it. An answer that would not work (a fixed address without
its prefix length such as `/24`, a gateway outside that network, a container ID already in use, more cores than the
host has) is refused with the reason, and the box asks again. Before anything is created, a summary asks to
confirm. The default models are Qwen3.5-9B Q4_K_M (sweeper, 5.7 GB),
gpt-oss-20b MXFP4 (reviewer, 12.1 GB) and LFM2.5-24B-A2B Q4_K_M (curator, 14.5 GB). Type `-` to skip one and download it
later on the Settings page, or paste another `.gguf` link. Temperatures, token limits and chunk sizes start at the
defaults in the code (`settings.py`, `tuning.py`) and can be changed on the Settings and Tuning pages.
At the end it prints the web address and a generated login.

A quick test with a tiny model and no questions:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/install.sh)" _ --small --yes
```

Options go after the `_`. All of them are listed with `--help`; the main ones:

| Option | Meaning |
|---|---|
| `--ctid N`, `--hostname NAME` | container ID (default: next free) and name |
| `--storage NAME`, `--disk GB` | where the container disk goes and its size |
| `--cores N`, `--memory MB` | container size |
| `--bridge NAME`, `--ip CIDR`, `--gw ADDR` | network (default: `vmbr0`, DHCP) |
| `--dns ADDR` | DNS server, or `host` for the Proxmox host's (default: the gateway with a fixed address) |
| `--gpus LIST` | which graphics cards of the host go into the container (`none`, `all`, or numbers such as `1,2`); without it the installer asks |
| `--backend vulkan\|cuda\|rocm` | the software llama.cpp runs on for the cards you picked; without it the installer asks |
| `--add-gpu CTID` | pass the GPUs you pick into an existing container and switch its models to them |
| `--sweeper-url`, `--reviewer-url`, `--curator-url` | model download links |
| `--small` | one tiny test model for all three, small container |
| `--no-models` | install without models |
| `--yes` | take every default |
| `--plain` | ask in plain text lines instead of dialog boxes |
| `--dry-run` | print what would be done, change nothing |

## After installing
1. Open the web address and log in. Change the password on the Settings page.
2. Upload a chat export (`.zip` or `.json`). The agent reads it in chunks; a fact is written to the vault only
   after the reviewer model has checked it against a quote from the chat. The Sweeper does not wait for the
   Reviewer: a chunk goes to the Reviewer's queue and the Sweeper reads the next conversation; when a review
   is done, that conversation is the next one the Sweeper works on (the Queue page shows both).
3. Models: Settings shows each model's server, memory use and limits, and can download other models. Each number
   has a usual range: a value outside it, or one that makes calls too big for a model's context, is saved after a
   warning instead of being refused. Only values that cannot work at all (a negative count, a probability above 1)
   are refused. Under Limits and guardrails, -1 turns a limit off; each limit's help line says what that means.

## Model groups and priority: which models work at the same time
By default **one model works at a time** and the others take turns: a call for a model that is not working waits, and the
model gets its turn when the one that has it is idle. The local model servers are therefore not started at boot; the turn
manager (in the web service) starts and stops them.

Under **Settings → Model groups**, a group is a list of models that are allowed to work at the same time, wherever they
run: **Add group** and tick them. A model can be in several groups. The models working at one time must all be in one
group, so models that no group lists together take turns, even on different machines.

Each piece of hardware (this server's CPU, this server's GPU, each external server on the Servers card) also has a
number: the most models that may work on it at once (default 1). Groups never raise it: two grouped models on a server
set to 1 still take turns there.

The same card has the **priority** list: drag the models into the order of the queue. When several wait to work, the
first in the list goes first. Priority never takes the turn from a model that is working.

- **Each model's card has two separate controls.** The **slider** (on or off) says whether the model takes part in the
  turns: off stops its server and it takes no turns, its calls wait until you turn it on; on lets the manager load it when it has
  work and its turn comes. **Hold to load / Hold to unload** starts or stops that server right now, ignoring every rule, and
  does not change the slider. With the slider on, the manager may undo a hand load or unload the next time it has a load or
  unload to do for a turn; with the slider off it never touches that model, so a model you turned off is yours to load and
  unload by hand for testing.
- **Memory.** Models that take turns on the same hardware are not all kept loaded: a model waiting for its turn is unloaded,
  and so is any server that does not belong with the ones working, whenever a turn changes hands. The one exception is two
  local models that run the same model file with the same settings: both stay loaded and swap turns, which costs nothing.
- **How a turn passes:** a model that still has work keeps its turn for at least the minutes set on that page
  (default 10), and always until its running call finishes; then the waiting model that is first in the priority list
  is loaded. A model that has had nothing to do for half a minute gives way at once. A model in the middle of an
  Assistant task (between its tool calls) is not given away.
- **The Curator** asks for its turn when the other local models have nothing to do, and gives it back when one wants
  to run.
- **Updating from an earlier version:** the servers that are running are kept as they are until another model needs
  its turn. After that, unless you made a group, the Sweeper and Reviewer no longer run together on one machine: add a
  group with both if your memory allows it.

## Stats
The **Stats** page (in the menu) shows memory per device as bars: this server's memory (each model loaded here, the rest, the file cache, free), and for each machine with a model runner its memory, each graphics card's memory (with the system RAM the card uses, GTT, which grows when the card's own memory is full). It also shows whether each runner is up to date, and the last server change. It only reads; nothing there changes a setting. It refreshes every 5 seconds while it is open.

## History: what happened behind the scenes
The **History** tab lists everything the models and you did, newest first, from the agent's logs. Filter by who did it
(Sweeper, Reviewer, Curator, Assistant, you, system) and by kind. Besides the vault work, it shows:
- **Assistant tools** and **Websites**: every look-up the Assistant made (search, open a file, Git repositories, web
  searches and the pages it opened), with what it asked for and a short start of what came back; its answers, with the
  full reply inside; the changes it drafted or proposed.
- **Vault changes**: every note created, changed or deleted, with **every changed line** (nothing is cut). The name on a
  change comes from whoever wrote it: the Assistant's note tools and your Undo say so (`actors.py`); anything else is
  guessed from where the file is (a note under `entities/` is labeled the Sweeper). The journal is a rolling record in files
  of about 4 MB: once it is over **History size (MB)** (Settings > Chats, default 1024), the oldest file is deleted as new
  entries come in, so it stays within that size give or take one file. -1 keeps everything. The tab shows every
  entry still on record, 50 rows at a time (**Load older**).
- **Git servers**: every pull and every commit.
- **Turns**: every time a model got its turn or gave it up, and why a model had to wait.
- **Settings**: model downloads (here and on a server), servers saved, groups saved, models loaded or stopped by you.
- **Model calls** (off until you tick it): every call to a model.

## Update
New versions come from this repository. The easiest way: **Settings → Updates** (at the bottom) shows the installed
and newest version, with **Check now** and **Update now**. The page checks for a newer version each time you open it,
and a **1** appears next to Settings in the menu when the last check found one. Update now runs the same updater as below and shows
its progress; the page reloads when it is done. When an update is waiting, a list under the buttons shows what each release
you have not applied yet changed, newest first. It comes from the release notes each release is published with, so a
release made before notes were added only shows its name. A collapsed **Recent releases** section lists the last 10 releases
(all that GitHub gives), marking the installed one and the ones not applied yet. Each release is one line you tap to open its notes;
the same goes for the releases not applied yet.

**Roll back** is on each release in the Recent releases list: open a release older than the one you are running and press **Roll
back to this version**. After a confirmation it installs that exact release the way an update does (it is downloaded and
checked, the current code is backed up, the services restart, and the page reloads). Your settings, login, models and vault are
not touched; a much older version may not understand settings made in newer ones. Only the last 10 releases are listed (all
that GitHub shows), and Update now brings you back to the newest. From the command line: `memory-agent-update --to <the full
40 character version>`, or `memory-agent-update --rollback` for the code from before the last update.

Or on the Proxmox host:

```bash
pct exec CTID -- /usr/local/bin/memory-agent-update            # install the newest version
pct exec CTID -- /usr/local/bin/memory-agent-update --check    # only say whether there is one
pct exec CTID -- /usr/local/bin/memory-agent-update --rollback # go back to the code from before the last update
```

The full path is needed with `pct exec`, which does not search `/usr/local/bin`. (Or run `memory-agent-update` in the
container's own console.) An update backs up the current code, replaces the
code and Python packages, restarts the services and checks that the web page answers. If that check fails it
puts the old code back by itself. Your login, settings, models and vault are never touched. llama.cpp is not
rebuilt by an update. To get a newer llama.cpp (a new model may need one), use **Settings → Updates → llama.cpp**: it
shows the release this container's llama-server was built from and the newest release, builds the newest one for the CPU
or GPU in use and switches to it only if the build works (the model servers that are running restart), and can put the
previous build back. The external servers are updated from their own section on the Servers card. The repository and branch it follows are in `/etc/memory-agent/source`.

## Uninstall
Everything lives in the container. Stop it and delete it in the Proxmox web interface, or on the host:
`pct stop CTID && pct destroy CTID`. This deletes the vault too; copy `/srv/memory-vault` out first if you want it.

## What it stores, and where (inside the container)
| Path | What |
|---|---|
| `/srv/memory-vault` | the markdown vault: summaries, timelines, entity notes, your uploaded chats under `raw/` |
| `/var/lib/memory-agent` | queues, logs, proposals, model settings, the hashed web login |
| `/etc/memory-agent` | `config.yaml`, model server settings, `web.env` with the first login, `source` (where updates come from) |
| `/opt/models` | model files |
| `/opt/memory-agent`, `/opt/llama.cpp` | the program and the model server |
| `/var/backups/memory-agent` | the code from the last three updates |

Nothing leaves the container unless you set up publishing (below), add Git servers, or point a model at an
external server on the Settings page.

## Color themes
A small drop-down in the top-right corner of every page picks the colors: **System** (the default: White when your device is
in light mode, Purple in dark mode), **White**, **Blue**, **Purple** or **Candy**. The choice is kept in the browser on that
device only, so your phone and your PC can differ.

## Chats
**Chat** in the menu opens a list of your chats over the menu (the arrow at its top left goes back to the menu). Tap a chat to open it, or
**+ New chat** to start another; the first message names a chat. Messages from before chats were separate are one chat, "Earlier
messages". Each chat is separate: the Assistant remembers only the messages of the chat you are in, and compresses each chat's memory on its own.
It has a `chats` tool to look at the list or read another chat when it needs something from there.

## Optional: the Assistant
A fourth model you chat with. On its card on the Settings page, choose a model (local) or an external server. Like the other
models it works when its slider is on or its server is up; there is no other switch. Plain chat messages then go to it;
`/fix` corrections stay with the Reviewer. Your chat is also saved as a conversation, one file a day under `raw/conversations`
in the same format as an imported chat, so the Sweeper reads it and the notes can find it. While it is not available your message waits for it; nothing else answers in its place.

- **Images and files:** the **+** beside Send offers Upload an image, Take a picture and Upload a file. A text or code file is read
  into your message whole, and a copy is kept in the vault under `raw/files`. An image reaches the model only when its server
  can look at images; otherwise the two image items are greyed out. For images, pick a vision model and keep its vision file
  (`mmproj-….gguf`, from the same Hugging Face page) in the same models folder. Then tick **Images** under the Assistant's
  **Server and where it runs** and press Apply all: the server is started with that file (it uses about 0.5 to 1.5 GB more
  memory, so it is off by default). The file is found next to the model by its name, or by the name inside it; with
  several, the F16 one. The status line under the tick says whether the server reports vision.
- **It looks things up itself:** it gets your message and nothing else, and uses its tools for the rest: all vault
  notes and raw chats, and the agent's own state and logs. There, files named like keys, tokens, passwords or env
  files, and everything in `/etc/memory-agent`, are never readable, and every result is scrubbed. Code it reads in
  its sandbox.
- **The code sandbox:** every Git server the Assistant has a token for is a private working copy that only it
  changes (under the state folder, in `sandbox/`). It has editor tools there (`list`, `grep`, `view`, `create`,
  `replace`, `insert`, `delete`, `rename`, `status`, `reset`) and `run`, which runs a shell command in the working
  copy so it can test what it wrote. A command runs under bubblewrap as an unprivileged user: it sees the working
  copy, that copy's own virtualenv and the system's programs (read only), and nothing else, not your vault, tokens
  or the agent's code. Git commands do not work there (the copy has no `.git`). Nothing stops a command by a timer;
  while one runs, the chat shows the command and for how long.
- **It asks before it removes its work:** `delete`, and `reset` when it would throw changes away, show a card under
  the message in the chat with the files and the Assistant's reason, and **Allow** or **Deny**. It waits for your
  answer, and nothing is removed unless you allow it. A deny tells it to fix the lines that are wrong instead. Shell
  commands run with `run` are not checked.
- **It must look before each change:** a change to a file is refused unless the Assistant viewed the lines it changes
  after the file last changed. `grep` does not count, and its own changes do not count as viewing, so it views the
  file again between changes.
- **Stop answer:** while a message is being answered, **Stop answer** shows at the top right of the message box. It ends the answer, and any
  command that is running; the message is marked Stopped and has **Send again**. What the Assistant had already
  changed in the sandbox or in your notes stays.
- **The sandbox has limited internet, only to hosts you allow:** a command can only reach http and https hosts
  through the agent's own proxy. Hosts the Assistant names for a command are asked under the message in the chat
  before it starts, with the exact command and the hosts, and **Allow once**, **Always allow these hosts** or
  **Deny**. A host the command reaches while it runs, without it having been allowed, is asked the same way there
  and then: that connection waits for your answer, and the chat asks you to stay on the page until the command
  finishes (some programs, pip among them, give up after about 15 seconds). Allow once lasts the rest of that
  answer. No question has a time limit, and the Assistant answers nothing else meanwhile. The Assistant is told
  which hosts were allowed, denied, not answered in time or allowed too late. An address on your own network is treated
  like any other host, and is marked as such when you are asked. The hosts you always allow are listed, and can be
  removed or added, under Settings → Chats → Sandbox internet.
- **Changing files in a Git repository, under your supervision:** when a change is finished the Assistant proposes
  the files it names. Each file, changed, new or deleted, waits on your Ask page as its own card, which shows exactly
  which repository (name, address, branch) and file, a summary, and the diff line by line. A file has one change
  waiting at a time: another proposal for that file is refused until you approve or reject it. On a Git server
  marked **read and write**, **Approve and commit** commits exactly that change to that one file and pushes it (as
  the bot named in `config.yaml`), using the Assistant's token for that server (or another model's, if it has none).
  Nothing is ever merged: a file the Assistant has not touched follows the repository; a file changed both in the
  sandbox and in the repository is refused until the Assistant takes the repository's version and makes its change
  again; and if the file changed after the card was made, approving commits nothing and a card says so. On a
  **read only** server nothing is queued or asked: the Assistant shows you the change in its answer, for you to
  apply, and says to set the server to read and write if you want it pushed. Under its answer, the files it read
  show as one line ("Notes used: N notes") with **See more**. Every commit is an ordinary commit in the repository's
  history, so it can be reverted.
- **Its replies are JSON and nothing else:** a reply is one answer, or exactly one tool call. A reply with anything
  outside the JSON (a sentence before a tool call, a code fence, plain text), broken JSON, or more than one tool call is
  not used and not shown: it is sent back to the Assistant saying exactly what is wrong (the text it put outside the
  JSON, or the line, column and character where the JSON breaks), as often as it takes, and the log records each time.
  Everything the app sends the Assistant starts with `HANDLER`, so it never mistakes it for you. Reasoning inside
  `<think>` tags is allowed.
- **It works in small steps:** the text it writes in one tool call (a file's text, the text to replace, a command) can be
  at most 400 characters (**Chat: characters per tool call** in Settings → Chats → Notes and messages). A bigger call is not run and is sent
  back with its size and what to do instead. A call that just failed, sent again unchanged, is not run again: it gets
  the same reason back.
- **Each chat has a to-do list:** the Assistant adds the steps of a longer task and ticks each off when it is done; the
  steps not done yet are shown to it after every message it is sent, also in later messages of that chat. **To-do** in
  the top bar of the Chat page opens the list from the right: you can add steps, tick them off, delete them, and mark
  a step **Required**. While a required step is not done, the Assistant's answer is sent back to it. It can still tick a
  step off itself, so this is a reminder, not a lock. The list is deleted with the chat.
- **It keeps trying:** if its server drops the connection, cannot be reached or answers with a server error, the Assistant
  tries the same step again (after 5 seconds, then 10, 20, 40, and every minute) for as long as its switch is on, and
  the chat shows what is happening under your message. What it had found so far is kept. A request the server refuses
  (for example one that is too big) is not repeated; that fails with the server's reason.
- **Its memory of a chat:** with every message the Assistant sees that chat only, never another chat's: one summary of
  everything older (the goal, what was decided, what was done, the files, what is still open, other facts), then the
  newest messages word for word. With each earlier reply it also sees what it did for that reply, one line per tool
  call (which file it viewed or changed, which command it ran and its exit code); the code writes those lines, not
  the model. Every chat is measured and compressed on its own. When one passes **Chat memory size that starts
  compression** (20,000 words by default), its oldest messages are written into its summary in one call, right after
  a reply, until only **Chats kept word for word** (6) are left. A message you send meanwhile cancels that call and is
  answered first. The summary has a fixed format that the code checks; an answer that does not fit is sent back with
  the reason. Nothing is written to the vault for this: the whole chat is already in `raw/conversations`. (Earlier
  versions kept one short summary per message and moved the oldest to `raw/chat-summaries/`; those notes stay, and a
  chat that still has such summaries takes them into its summary at its next compression.) Nothing stops a chat: the
  size only starts the shrinking. The summary is asked to stay under **Summary length** (1,000 words). If a summary cannot be written, an
  Ask card says why and offers **Try again**. Above the message box, on the left, one line shows the chat's summary
  and its whole memory in words against that size ("Summary 640 words · chat memory 5,200 of 20,000 words").
  **Compress the chat memory now**, on the Chats card under Settings (Memory and compression), runs a compression as
  soon as no message is being answered, exactly as if the size had been passed.
- **Updated files:** when a chat says a file was updated, the Sweeper looks for that file in your Git servers (read only; it needs a Sweeper token under
  Settings → Git servers), checks the commits made after the chat, and if one makes the update the chat describes and the Reviewer agrees, writes a note of
  type `updated-file` under `files/updated/`: the file as of that commit, the git diff, and links to the chat, the saved original and the commit. The look-up
  for one chat stops after **File look-up time per chat** (60 s). Nothing here pushes to Git.
- **Local notes:** the Assistant has `write_note`, `edit_note` and `move_note` for notes in your vault (never Git; `raw/` is refused).
  `write_note` only creates new notes: it is refused for a note that already exists, which changes only with `edit_note`. They
  happen at once, and an Ask card shows the diff with **OK** (keep) and **Undo** (restore; refused if the note changed again since). Files in a Git server it changes in its sandbox (above), which still waits for your approval.
- **The web (Settings → Chats → Web access, off by default):** when on, the Assistant can search the web (DuckDuckGo, or your
  own SearXNG) and read pages (its prompt says to try the vault and your Git servers first, but nothing enforces it), and
  only a few look-ups per message (a limit on its card). Under its reply, one line says "Used the web: N searches,
  N pages" with **See more** for every query and page; the reply itself names its sources. This container makes the
  requests: pages on your own network, this machine and link-local addresses are refused (also after a redirect),
  no cookies or keys are sent, and page text is treated as untrusted. The Sweeper, Reviewer and Curator have no tools
  that could use the web.
- **Git servers** (Settings): add each repository with a name, what it is for, its HTTPS address, read only or
  read and write, and a token per model. A model without a token cannot read it. Tokens are stored root-only in
  `/etc/memory-agent/git/` and are never shown again or sent to a model. Nothing is pushed except a change you
  approved on an Ask card, and only to a server marked read and write.

## Terminal (CLI)
Chat with the Assistant from a terminal on your own devices, with a shell it can use there. Install it with one line:
```
curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/cli/install.sh | bash
```
Then run `vault`. It asks for the server's address and your login once. Commands on the allow list run at once; anything else waits for you to allow or deny it. Type /help for the commands.

## Optional: the Helper
A small fifth model that works for the Assistant on a server of its own, for example an old 4 GB card in a separate container with the model runner. It works outside the turns: it never waits for another model and never makes one wait. Choose its external server on its card; a server another model uses is refused.

- Jobs: the Assistant hands it small jobs (find where something is, read a file, write one small change) and carries on with its own work. Up to the Helper server's slots run at once; more wait in line. Each result reaches the Assistant with its next tool result. The Assistant cannot answer you while a job runs or an edit waits for its decision.
- What it can do: read the vault, state, logs and the Assistant's sandbox. It cannot run commands, use the web or change notes. Every quote in its answers is checked against the file before the Assistant sees it. If it finds nothing, it says so, and the code lists what it searched.
- Its edits: it proposes changes to sandbox files, which reach the sandbox only when the Assistant approves them. A rejected edit goes back to it with the reason. Pushing to Git still waits for you on an Ask card, as before.
- A job runs until it answers or its context fills, unless the Assistant gives it a limit (the most replies from the Helper, counting tool calls and replies that were sent back). A reply exactly like the one just sent back is not checked again: the Helper gets the same reason. A job that fails or stops says why, and the Assistant can start it again.
- Chat memory: after each answer, the Helper writes that message into the chat's summary. The Assistant sees it from your next message on. The newest messages still reach it word for word as before. Past "Chat memory size that starts compression", the oldest stop being sent (they are already in the summary) until "Chats kept word for word" are left. A message only stops being sent once it is in the summary.
- Answering chats: in a chat's + menu, "Answer with the Helper" has the Helper answer that chat instead of the Assistant, with the same instructions and tools, on the Helper's server. It stays on for that chat until you switch back. The Helper answers one message at a time, at the same time as the Assistant; messages in one chat are answered in order. Each answer gets the Helper's context divided by its slots.
- When the Helper is off or its server is down, everything works as it did before: the Assistant is told the Helper is off and compresses chat memory itself.

## Optional: a GPU in the container
The local models run on the CPU by default. To run them on a GPU of the Proxmox host instead, the GPU has to be passed into
the container. That needs Proxmox VE 8.1 or newer.

- **New install:** when the host has graphics cards, the installer lists them and asks which ones go into the container,
  none, one or several (or use `--gpus 1`, `--gpus 1,2`, `--gpus none`). Then it asks which software llama.cpp runs on for
  exactly those cards: **Vulkan** (AMD, Intel, NVIDIA; the default), **CUDA** (NVIDIA) or **ROCm** (AMD), with
  **(recommended)** next to the one it expects to be fastest (`--backend` answers it). For CUDA it installs the NVIDIA
  driver libraries matching the host's driver and the CUDA toolkit inside the container; for ROCm, AMD's packages.
  CUDA and ROCm are best effort; Vulkan is the one that is well tried. Nothing is passed in that you did not pick.
- **Several containers on one machine:** run the installer once per container and pick different cards each time (for
  example `--gpus 1` for one container and `--gpus 2` for the next). A container only gets the devices of the cards you picked.
  ROCm shares one compute device (`/dev/kfd`) between all AMD cards, so with ROCm the render device you pass is what separates them.
- **Existing container:** on the Proxmox host, run
  ```bash
  bash -c "$(curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/install.sh)" _ --add-gpu <container ID>
  ```
  It asks which cards and which software, passes the cards in, restarts the container, and switches its local models to them.
- **Settings → Servers** shows this server's hardware: whether the GPU is set up and which GPU the container sees, with
  a button to set it up (or go back to CPU only). Setting it up rebuilds llama.cpp (this takes a while), then restarts the
  model servers; if the build fails, nothing changes. After that each model's **Where it runs** offers "Local model on
  this server CPU" and "Local model on this server GPU". On the GPU a model puts all its layers there unless GPU layers is
  set under its Advanced server flags, and the GPU's memory is what limits the context. A model set to the CPU runs with
  the GPU switched off, so CPU and GPU models can work at the same time.

## Optional: a model on another machine (model runner)
Any of the four models can run on another machine, for example a PC with a GPU. Add the machine once under
**Settings → Servers → Add server**, then pick it in **Where it runs** on the model's card.

On its own, the agent only sends that server its calls. llama-server cannot change its model, context or slots
while it runs, so the card cannot change them either. To set them from the card, run the **model runner** on that
machine: `model_runner.py` from this repository. It is one file and needs only Python 3.8 or newer (Linux, Windows
or macOS). It starts llama-server, and restarts it with new settings when you press Apply all on the card.

### Quick install for a GPU machine (one line)
For a new GPU machine, one script does what steps 1 to 5 below do by hand: it looks at the graphics cards, lets you pick
the software llama.cpp runs on, downloads the runner, sets llama.cpp up for it, starts the runner as a service, and prints
the **address**, the **API key** and the **runner token** to type into **Settings → Servers → Add server** (step 6).
Run it as root:

- **Proxmox** (creates a Debian container, passes the GPUs you pick into it, builds llama.cpp inside; it asks for
  anything you do not give as an option, and always asks the disk, memory and cores. Like the main installer, it asks in
  blue dialog boxes with a Default or Advanced choice and a last box to confirm; add `--plain` for plain text lines):
  ```bash
  bash -c "$(curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/scripts/runner-proxmox.sh)"
  ```
- **Podman** (the llama.cpp server runs in a container the runner creates when you apply the first settings):
  ```bash
  bash -c "$(curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/scripts/runner-podman.sh)"
  ```
- **Docker**:
  ```bash
  bash -c "$(curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/scripts/runner-docker.sh)"
  ```

**Which cards go in.** The script first lists the cards it finds and asks which of them go into the container: none, one or
several (`1`, `1 2`, `all`, `none`). Nothing is passed in that you did not pick, and the software question below is about
exactly the cards you picked. `--gpus 1,2` (or `--gpus none`) answers it. With a terminal the script always asks. Without a
terminal, or with `--yes`, it carries on by itself only when the machine has exactly one card; with several it stops and asks
you to pass `--gpus`.

**The software choice.** For those cards the script offers **Vulkan** (works on AMD, Intel and NVIDIA; it is the
default, so pressing Enter takes it), **CUDA** (NVIDIA) and **ROCm** (AMD). It puts **(recommended)** next to the one it
expects to be fastest here: CUDA for an NVIDIA card whose driver and container support are in place, ROCm for an AMD card
ROCm supports (RX 6000 and newer, Instinct) when its compute device is there, otherwise Vulkan. Each line says what is
missing for it. `--backend vulkan|cuda|rocm` skips the question, and `--yes` takes Vulkan. With CUDA and Podman the script
writes the NVIDIA device list Podman needs (`/etc/cdi/nvidia.yaml`) when the toolkit is installed but the list is not;
with Docker the NVIDIA container toolkit has to be set up already. All layers go on the GPU (a model's card can change
GPU layers). On Proxmox, CUDA and ROCm are installed inside the container from NVIDIA's and AMD's repositories and need the
host's driver; they are best effort and not as well tried as Vulkan.

Options go after the command, for example `bash -c "$(curl ...)" _ --models /data/models --llama-port 8081`; add
`--help` to see them all and `--dry-run` to see what a script would do without changing anything. Models are kept in
`/opt/models` (Proxmox) or `/srv/llama-models` (Podman, Docker), and you download them from the Servers card (see
"Download and delete models on that machine" below). The runner keeps the key and token in `model_runner.json`, readable
by root only. The runner updates itself along with the agent: when the agent is updated and its copy of `model_runner.py` is different from the runner's, it asks the runner to update. The runner downloads the file from GitHub at the agent's exact commit (from this repository, or `"repo": "owner/name"` in `model_runner.json`), installs it only if it matches the agent's copy, and restarts. A llama-server it runs as a program restarts with it; one in a container keeps running. It updates at once; calls running there are stopped first, as Apply does. While the runner cannot be reached, the agent waits and updates it as soon as it can be reached. The Stats page shows whether each runner is up to date, and why an update failed. A runner installed before this cannot update itself: update it once by hand with the same script and `--update` (Proxmox: `--update <container ID>`); keys, models and settings stay. The runner starts llama-server again by itself if it dies (waiting longer after each quick death); stopping it from a model's card keeps it stopped.

The runner can also update llama.cpp on its machine. In the server's section on the Servers card, under Test connection, Save and Remove, a line shows which llama.cpp build the runner uses and on what (Vulkan, CUDA, ROCm, CPU or Metal), and the newest build it can take. For a llama-server it runs as a program, Update to the newest build downloads llama.cpp's own archive for that system, processor and backend from GitHub (for CUDA, the newest CUDA version the driver supports, with its CUDA runtime), checks it against the sha256 GitHub lists, unpacks it into its own folder `llama.cpp/<build>` next to `model_runner.py`, checks that it runs, and uses it from then on; your own llama-server is not touched. A runner that manages a container switches to that build's image from ghcr.io/ggml-org/llama.cpp and recreates the container with the same settings. Images are not made for every build, so a container is offered the newest build that has an image for its backend, and a container with another image cannot be updated from here. A model running there restarts with the new build and loads with no time limit; if it cannot load, its card says so in red. Put back returns to the build used before. When a download, check or test fails, nothing is changed.

The runner also limits llama-server's prompt cache in RAM (`--cache-ram`), which otherwise keeps up to 8 GB of recent prompts and can fill a container's memory until it crashes. The cache is set to two thirds of the machine's memory limit (the container's own limit in an LXC), which leaves the last third for llama-server itself and the files it uses, so llama-server starts once. When the cache is full, llama-server drops the oldest prompts.

Steps 1 to 5 below are the manual way, for a machine the scripts do not cover. They run on the other machine.
Steps 6 and 7 are on the Settings page.

### 1. Find out how llama-server runs there
```bash
podman ps        # or: docker ps
```
- **A llama.cpp container is listed** (image `ghcr.io/ggml-org/llama.cpp:...`): follow the **container** steps.
  Note its name (the last column, for example `llama`).
- **Nothing is listed:** llama-server runs as a program. Follow the **program** steps.

Do not paste the output of `podman inspect` or `ps` anywhere: it shows the whole command, including the
`--api-key` value.

### 2. (container) Check what starts it, and which devices it has
The runner has to be the only thing that creates the container. A systemd service or a Podman **Quadlet** that
runs it would replace the runner's container every time the runner changes it: the change seems to apply, and
moments later the old settings are back. You turn it off in step 4; for now, only check:
```bash
systemctl --user list-units --all | grep -i llama
ls ~/.config/containers/systemd/
```
If there is a `.container` file for it (a Quadlet), note the devices it gives the container, for step 3:
```bash
grep -i AddDevice ~/.config/containers/systemd/*.container        # for example: AddDevice=/dev/dri
```
Leave the container running: setup in step 3 reads it.

### 3. Set up the runner
```bash
mkdir -p ~/model-runner && cd ~/model-runner
curl -fsSLO https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/model_runner.py
```
- **Container:**
  ```bash
  python3 model_runner.py --setup --adopt llama --device /dev/dri
  ```
  Use the container's name from step 1. Add `--engine docker` for Docker. Give every device the container needs:
  `--device /dev/dri` for a GPU through Vulkan (AMD, Intel, NVIDIA), `--device /dev/kfd --device /dev/dri` for ROCm.
  Podman does not report devices that a Quadlet added, so the runner cannot see them by itself. Check the
  **Devices it will get** line in what setup prints: if it says none, the model runs on the CPU.
  The runner reads the container's image, models folder, port, security options and command, and keeps
  everything in that command it does not manage (such as `--jinja` and `--api-key`).
- **Program:**
  ```bash
  python3 model_runner.py --setup --llama /path/to/llama-server --models /path/to/models
  ```
  On Windows: `python`, and the path to `llama-server.exe`. Stop any llama-server you started yourself; the
  runner starts its own.

Setup prints a **token** once. Keep it for step 6. Running setup again makes a new token, and the old one stops
working. Other options: `--port` (the runner's port, default 8090), `--listen` (default `0.0.0.0`), and for a
program `--llama-port` (llama-server's port, default 8080).

### 4. Turn off the old service, and run the runner as a service
**(container) If step 2 found a Quadlet or service, turn it off now.** A Quadlet: move its file out of the folder
(it is kept, so you can go back), then stop it. This also removes the container; the runner creates its own next.
```bash
mkdir -p ~/quadlet-backup
mv ~/.config/containers/systemd/llama.container ~/quadlet-backup/
systemctl --user daemon-reload
systemctl --user stop llama.service
```
A plain systemd service: `systemctl --user disable --now <its name>.service`. To go back later, stop the runner,
move the file back, run `systemctl --user daemon-reload`, and start the service.

Then run the runner as a systemd user service that starts at boot (Linux). When it starts and the container is not
running, it creates it with its saved settings:
```bash
mkdir -p ~/.config/systemd/user
printf '[Unit]\nDescription=Model runner\n\n[Service]\nExecStart=/usr/bin/python3 %%h/model-runner/model_runner.py\nRestart=on-failure\n\n[Install]\nWantedBy=default.target\n' > ~/.config/systemd/user/model-runner.service
systemctl --user daemon-reload
systemctl --user enable --now model-runner
loginctl enable-linger $USER
systemctl --user status model-runner      # should say: active (running)
```
Windows: a scheduled task "At log on" that runs `python C:\path\to\model_runner.py`.

Starting the runner by hand while the service runs fails with "Address already in use". That is expected: the
service already has the port.

### 5. Open the runner's port
The agent must reach the runner (port 8090) as well as llama-server (8080). On Fedora, Bazzite and other
firewalld systems:
```bash
sudo firewall-cmd --add-port=8090/tcp --permanent && sudo firewall-cmd --reload
```
Keep both ports on your local network.

### 6. Add the server and connect the card
Under **Settings → Servers → Add server**:
- **Name:** anything, for example Gaming PC.
- **Address:** `http://<that machine>:8080`, and its **API key** if llama-server has one.
- **Runner address:** `http://<that machine>:8090`. Type it in full: the gray text in an empty box is only an
  example.
- **Runner token:** the token from step 3.
- **Models that may work on it at the same time:** 1 unless that machine can serve more (see Model groups).

Press **Add**. Then, on the model's card under **Server and where it runs**, set **Where it runs** to that server and
press **Apply all**. A **Runner:** line appears under the token, and should say "llama-server ready". The note
above Context changes to "Managed through the runner on that machine".

### 7. Change settings and check them
- **Model on that server** is the model. Its list also shows the model files on that machine.
- Set **Context** and **Parallel slots**, and under **Advanced server flags** GPU layers, cache types and so on.
  (Threads is not shown for an external server; llama-server there picks its own.)
- Press **Apply all** and choose **Apply now**. The runner restarts llama-server there, which takes about a minute.

To check it worked: the server line at the top of the card no longer says "running with … tokens of context, not
the … you set", and the Thinking tab shows the new context. llama.cpp rounds the context up to a multiple of 256.

### Download and delete models on that machine
With a runner, the server's entry on **Settings → Servers** has **Models on that machine**: the model files there with
their sizes, a box to paste a `.gguf` link, and a delete button for each file. The download happens on that machine,
straight from the link (Hugging Face links start at once; any other host asks for your OK first). Deleting a model that
a card still uses warns you first. Download a model, then pick it under **Model on that server** on a card and press
Apply all.

### Use the same server for other models
Pick the same server in **Where it runs** on any model's card; the address, keys and runner are kept once, on the server.
Changing the server on the Servers card updates every model that uses it. A server's number says how many of those
models may work on it at the same time (1: they take turns). **Remove** deletes a server; models that used it keep
their settings.

Two models on the same runner share one llama-server. Give them the same model, context and slots, or each Apply
all restarts it with the other's settings; Apply all warns about this.

### If it does not work
| What you see | What it means |
|---|---|
| Runner line: "cannot reach the runner" | The runner is not running (step 4), or the firewall blocks 8090 (step 5). |
| Runner line: "the runner rejected the token" | Wrong token, or setup was run again since. Paste the newest one. |
| No Runner line, and the card still shows only Context | Runner address is empty. Type it (step 6). |
| Ask card "did not take the new settings", ending in a llama-server error | It did not start with them, for example the context does not fit in the GPU's memory. The old settings are back. Lower the context, or set Key/Value cache type to `q8_0`. |
| Ask card "did not take the new settings" with llama-server still loading, or "no container with name" | Something else replaced the container: a Quadlet or service is still running it (step 2). |
| The model is slow and the GPU's memory is not used | The container has no GPU device. Run setup again with `--device` (step 3). |

What the runner does and does not do: every request to it needs the token. It uses only model files in its models
folder, passes a flag only if that llama-server's own `--help` lists it, and runs only the configured program or
container engine, never through a shell. New settings are kept even if llama-server does not come up with them (it waits as long as
loading takes); the card then shows what llama-server said. Hold to stop / Hold to start on the card stops and starts that llama-server. Stopping the runner stops a
llama-server program it started; a container keeps running. Its log, `model_runner-llama.log` next to the script,
never contains the API key.

## Security notes
- The web page is plain HTTP on port 8000. Keep it on your local network, or put a reverse proxy with HTTPS
  in front of it. Do not expose it to the internet.
- The first password is generated at install time and printed once. It is in `/etc/memory-agent/web.env`
  (root only). Once you change it on the Settings page, the login uses a salted hash and the first password
  stops working.
- The container is unprivileged. Inside it the services run as root, because they start and stop the
  model servers.
- Uploaded chats are scrubbed for keys, tokens and passwords before they are stored, but treat the vault as
  private: it is your conversations.

## Optional: publishing notes to a Gitea repository
The agent can open pull requests with reviewed notes on a Gitea server. This is off after installing.
To turn it on, inside the container (`pct enter CTID`):
1. In `/etc/memory-agent/config.yaml`, set `gitea.url` and `gitea.vault_repo` (and optionally `bot_name`, `bot_email`).
2. Put a Gitea access token with write access to that repository in `/etc/memory-agent/publish.env`
   as `GITEA_WRITE_TOKEN=...`.
3. Make `/srv/memory-vault` a clone of that repository.
4. `systemctl enable --now memory-publish`.

## Optional: host CPU speed control
The Servers card on the Settings page can change the host's CPU power state through a small helper on the Proxmox host. The helper
is not part of this install yet. Without it the card says no helper is set up.

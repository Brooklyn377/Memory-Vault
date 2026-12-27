# Memory agent
> **Work in progress.** This project is under active development. Things may break, features may change or be removed
> between updates, and settings or saved data may need to be redone. Keep backups of anything you care about (your vault
> and the agent's state folder), and read what an update changes before you apply it. Use it at your own risk.
A documentation agent that runs on your own hardware. It reads exported chats, writes a markdown vault of
summaries, timelines and notes, and checks every fact against a quote from the chat before anything is written.
The models run locally through llama.cpp. Everything is in one Proxmox container with a web page.
## At a glance
- Everything runs in **one Proxmox container** on your own hardware, with a web page on plain HTTP port 8000.
- **Five model roles:** a Sweeper reads chats, a Reviewer checks every fact against a quote,
  a Curator polishes notes, an Assistant answers your chat and uses tools, a Helper does small jobs elsewhere.
- Models run **locally through llama.cpp**: on the container CPU, on a passed-through GPU, or on another
  machine through the model runner. No model files are included; the installer downloads what you pick.
- Nothing leaves the container unless you set up publishing, Git servers, or an external model server.
- A fact reaches the vault only after the Reviewer has checked it against a quote from the chat.

## Documentation
Everything else lives in [`docs/`](docs/index.md), one topic per page.
| Page | What is on it |
|---|---|
| **[Index](docs/index.md)** | every page, grouped by topic |
| [Install](docs/install.md) | requirements, the one-line installer and its options, after installing |
| [Model groups](docs/model-groups.md) | which models work at once, hardware limits, the priority queue |
| [The Assistant](docs/assistant.md) | what it sees, its tools, the sandbox, Git servers, chat memory |
| [Update](docs/update.md) | the Settings page, the CLI flags, roll back, rebuilding llama.cpp |
| [Stats and History](docs/stats-history.md) | what the Stats page shows, every History entry type, the journal size limit |

## Install
In the Proxmox host shell, as root:
```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/install.sh)"
```
It asks for the container, storage, network and which models to download, one question at a time.
Every option and what to do after installing: [docs/install.md](docs/install.md).

## Model groups and priority

By default **one model works at a time** and the rest take turns.

A **group** is a list of models allowed to work at the same time, wherever they run.

Each piece of hardware has its own limit (default 1), and the priority list on that card decides which waiting model is loaded next.

The full rules, the slider and hold controls on each model card, and how a turn passes: [docs/model-groups.md](docs/model-groups.md).

## Stats and History

**Stats** (in the menu) shows memory per device as bars: this server's, and for each machine with a model runner its memory and each graphics card'. It also shows whether each runner is up to date. It only reads; nothing there changes a setting.

**History** lists everything the models and you did, newest first, from the agent log: the Assistant tool look-ups and answers, every vault change with every changed line, Git pulls and commits, turns a model got or gave up, settings changes.

The Stats page in detail, and every History entry type: [docs/stats-history.md](docs/stats-history.md).

## Update

New versions come from this repository. The easy way is **Settings → Updates**, which shows the installed and newest version and applies them.

An update backs up the current code, replaces the code and Python packages, restarts the services and checks that the page answers; if that check fails it puts the old code back by itself. Your login, settings, models and vault are never touched.

**Roll back** to any of the last 10 releases from the page, or with `memory-agent-update --rollback`. **llama.cpp is not rebuilt by an update**; it has its own button on that page.

The Settings page in detail, every command-line flag, and rebuilding llama.cpp: [docs/update.md](docs/update.md).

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

## The Assistant (optional)

A fourth model you chat with. On its card on the Settings page, choose a model (local) or an external server; it works when its slider is on or its server is up, and plain chat messages then go to it (`/fix` corrections stay with the Reviewer).

Your chat is saved as a conversation, one file a day under `raw/conversations`, so the Sweeper reads it and the notes can find it.

It gets your message and nothing else, and uses its tools for the rest: your vault notes and raw chats, and its own state and logs. Every change is made in a **code sandbox**, a private working copy that only it changes, and `delete` and a destructive `reset` wait on an **Allow** or **Deny** card in the chat.

Changes to a Git repository are proposed file by file, and only a server marked **read and write** is ever pushed to.

All of it on one page: [docs/assistant.md](docs/assistant.md).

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

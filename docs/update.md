# Update

[← Index](index.md) · [README](../README.md)

How to apply a newer version from the command line or the web page, roll back, and rebuild llama.cpp.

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

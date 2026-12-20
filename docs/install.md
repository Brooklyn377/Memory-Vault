# Install

[← Index](index.md) · [README](../README.md)

Requirements, the one-line installer and its options, and the first three things to do after it finishes.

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

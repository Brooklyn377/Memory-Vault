#!/usr/bin/env bash
# Installs the Memory-Vault CLI (vault) for you alone: its own virtualenv in ~/.local/share/memory-vault-cli, with rich and
# prompt_toolkit installed there only, and a small launcher on your PATH. Deleting that folder and the launcher removes it.
#   curl -fsSL https://raw.githubusercontent.com/Brooklyn377/Memory-Vault/main/cli/install.sh | bash
# Answers are read from your terminal (/dev/tty), since the script itself comes in through the pipe.
set -euo pipefail

REPO="${VAULT_REPO:-Brooklyn377/Memory-Vault}"
DIR="$HOME/.local/share/memory-vault-cli"
if [[ -n "${PREFIX:-}" && -d "${PREFIX:-}/bin" && "${PREFIX:-}" == *com.termux* ]]; then
    TERMUX=1; BIN="$PREFIX/bin"
else
    TERMUX=0; BIN="$HOME/.local/bin"
fi

ask() {   # ask "question" -> 0 for yes (Enter is yes)
    local a=""
    printf '%s ' "$1" > /dev/tty
    read -r a < /dev/tty || a="n"
    [[ -z "$a" || "$a" =~ ^[Yy] ]]
}

offer() {   # offer "what is missing, as a question" "command": runs it after your yes
    local q="$1" cmd="$2" code=0
    if ! ask "$q"; then
        echo "Not installed. The CLI needs it: run \"$cmd\" yourself, then the install line again."
        exit 1
    fi
    bash -c "$cmd" < /dev/tty || code=$?
    if (( code )); then
        echo "\"$cmd\" failed (exit $code). Nothing else was changed."
        exit 1
    fi
}

echo "Installing the Memory-Vault CLI into ~/.local/share/memory-vault-cli"

if ! command -v python3 > /dev/null; then
    if (( TERMUX )); then
        cmd="pkg install python"
    elif command -v apt-get > /dev/null; then
        cmd="sudo apt install python3 python3-venv"
    else
        echo "python3 is missing and this script does not know how to install it on this system. Install python3, then run the install line again."
        exit 1
    fi
    offer "python3 is missing. Install it now with \"$cmd\"? [Y/n]" "$cmd"
fi

probe="$(mktemp -d)"
trap 'rm -rf "$probe"' EXIT
if ! python3 -m venv "$probe/v" > /dev/null 2>&1; then
    if command -v apt-get > /dev/null && (( ! TERMUX )); then
        offer "python3 cannot make a virtualenv. Install python3-venv now with \"sudo apt install python3-venv\"? [Y/n]" "sudo apt install python3-venv"
    else
        echo "python3 cannot make a virtualenv. Install python3-venv first: sudo apt install python3-venv"
        exit 1
    fi
fi

# The newest commit on main: the files are fetched at it, and it is what the CLI says it is
commit="$(python3 -c "import json,sys,urllib.request;print(json.load(urllib.request.urlopen('https://api.github.com/repos/$REPO/commits/main',timeout=30))['sha'])")"

mkdir -p "$DIR" "$BIN"
[[ -x "$DIR/venv/bin/python" ]] || python3 -m venv "$DIR/venv"
for f in vault.py requirements.txt; do
    curl -fsSL -o "$DIR/$f.new" "https://raw.githubusercontent.com/$REPO/$commit/cli/$f"
    mv "$DIR/$f.new" "$DIR/$f"
done
"$DIR/venv/bin/pip" install -q --disable-pip-version-check -r "$DIR/requirements.txt"
"$DIR/venv/bin/python" -m py_compile "$DIR/vault.py"
printf '{"commit": "%s", "repo": "%s"}\n' "$commit" "$REPO" > "$DIR/version.json"

printf '#!/bin/sh\nexec "%s/venv/bin/python" "%s/vault.py" "$@"\n' "$DIR" "$DIR" > "$BIN/vault"
chmod 755 "$BIN/vault"

echo "Installed. Run: vault"
case ":$PATH:" in
    *":$BIN:"*) ;;
    *) echo "~/.local/bin is not on your PATH. Add it: echo 'export PATH=\$HOME/.local/bin:\$PATH' >> ~/.bashrc then open a new terminal." ;;
esac

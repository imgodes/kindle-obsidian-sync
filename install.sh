#!/usr/bin/env bash
# Links the CLI into ~/.local/bin and the Claude skill into ~/.claude/skills,
# and creates a config file from the example if none exists.
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/bin" "$HOME/.claude/skills" "$HOME/.config/kindle-obsidian-sync"
ln -sfn "$root/bin/kindle-sync" "$HOME/.local/bin/kindle-sync"
ln -sfn "$root/skills/gdsh-kindle-sync" "$HOME/.claude/skills/gdsh-kindle-sync"
cfg="$HOME/.config/kindle-obsidian-sync/config.json"
if [ ! -f "$cfg" ]; then
  cp "$root/config.example.json" "$cfg"
  echo "Created $cfg: edit 'vault' and 'books_dir'."
fi
echo "Installed: kindle-sync -> ~/.local/bin, skill -> ~/.claude/skills/gdsh-kindle-sync"

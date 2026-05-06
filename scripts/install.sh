#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="${AGY_INSTALL_DIR:-$HOME/.local/bin}"
BIN_PATH="$INSTALL_DIR/agy-agent"

mkdir -p "$INSTALL_DIR"

cat >"$BIN_PATH" <<EOF
#!/usr/bin/env bash
set -euo pipefail

PROJECT="$PROJECT_DIR"

export PYTHONPATH="\$PROJECT/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec python -m antigravity_harness.cli "\$@"
EOF

chmod +x "$BIN_PATH"

ensure_path_line() {
  local file="$1"
  local line="$2"
  local marker="$3"

  touch "$file"
  if ! grep -Fq "$marker" "$file"; then
    {
      printf '\n# %s\n' "$marker"
      printf '%s\n' "$line"
    } >>"$file"
  fi
}

case ":$PATH:" in
  *":$INSTALL_DIR:"*) ;;
  *)
    ensure_path_line "$HOME/.bashrc" 'case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac' "Antigravity Harness PATH"
    if [ -f "$HOME/.zshrc" ]; then
      ensure_path_line "$HOME/.zshrc" 'case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac' "Antigravity Harness PATH"
    fi
    if [ -d "$HOME/.config/fish/conf.d" ]; then
      fish_conf="$HOME/.config/fish/conf.d/agy-agent.fish"
      if [ ! -f "$fish_conf" ]; then
        printf 'fish_add_path "$HOME/.local/bin"\n' >"$fish_conf"
      fi
    fi
    ;;
esac

printf 'Installed agy-agent at %s\n' "$BIN_PATH"
printf 'Run: agy-agent doctor\n'

if "$BIN_PATH" --help >/dev/null; then
  :
else
  printf 'Install completed, but validation failed. Check Python and project path.\n' >&2
  exit 1
fi

case ":$PATH:" in
  *":$INSTALL_DIR:"*) ;;
  *) printf 'Open a new shell or run: source ~/.bashrc\n' ;;
esac

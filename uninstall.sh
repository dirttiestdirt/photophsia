#!/usr/bin/env bash
# PHOTOPSIA uninstaller. Removes only what the installer created. Never touches ~/.config/cava.
set -uo pipefail

CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
CACHE_HOME="${XDG_CACHE_HOME:-$HOME/.cache}"
PREFIX="${PREFIX:-$HOME/.local}"
DATA="$PREFIX/share/photopsia"
BIN="$PREFIX/bin/photopsia"
CONF_DIR="$CONFIG_HOME/photopsia"
YES=0; PURGE=0
for a in "$@"; do case "$a" in -y|--yes) YES=1 ;; --purge) PURGE=1 ;; --prefix=*) PREFIX="${a#--prefix=}"; DATA="$PREFIX/share/photopsia"; BIN="$PREFIX/bin/photopsia" ;; -h|--help) echo "usage: uninstall.sh [--yes] [--purge]   (--purge also deletes ~/.config/photopsia)"; exit 0 ;; esac; done
ask() { (( YES )) && return 0; local a; read -r -p "$1 [y/N] " a; [[ "$a" =~ ^[Yy] ]]; }

echo "Stopping PHOTOPSIA if it is running..."
if [[ -x "$BIN" ]]; then "$BIN" stop || true
elif [[ -f "${XDG_RUNTIME_DIR:-/tmp}/photopsia.pid" ]]; then kill "$(<"${XDG_RUNTIME_DIR:-/tmp}/photopsia.pid")" 2>/dev/null || true; fi

PKGS=()
[[ -f "$DATA/installed-packages.txt" ]] && mapfile -t PKGS < <(sort -u "$DATA/installed-packages.txt")

if [[ -L "$BIN" ]] || grep -q 'PHOTOPSIA launcher' "$BIN" 2>/dev/null; then rm -f "$BIN" && echo "removed $BIN"; fi
rm -f "$PREFIX/share/applications/photopsia.desktop" "$PREFIX/share/man/man1/photopsia.1" && echo "removed desktop entry and man page"
rm -rf "$CACHE_HOME/photopsia" && echo "removed cache ($CACHE_HOME/photopsia)"
rm -f "${XDG_RUNTIME_DIR:-/tmp}/photopsia.pid" "${XDG_RUNTIME_DIR:-/tmp}/photopsia.lock"

if [[ -d "$CONF_DIR" ]]; then
  if (( PURGE )) || ask "Also delete your PHOTOPSIA settings ($CONF_DIR)?"; then rm -rf "$CONF_DIR" && echo "removed $CONF_DIR"; else echo "kept $CONF_DIR"; fi
fi

# Remove the app directory last: this script may be running from inside it.
if [[ -d "$DATA" ]]; then
  if (( ${#PKGS[@]} )); then echo; echo "The installer added these packages: ${PKGS[*]}"; fi
  rm -rf "$DATA" && echo "removed $DATA"
fi
if (( ${#PKGS[@]} )); then
  echo "To remove them too (only if nothing else uses them):  sudo pacman -Rns ${PKGS[*]}"
fi
echo "Done. Your CAVA config (~/.config/cava) was never touched."

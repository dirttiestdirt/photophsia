#!/usr/bin/env bash
# PHOTOPSIA installer. Per-user (no root except for pacman), never touches ~/.config/cava.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
PREFIX="${PREFIX:-$HOME/.local}"
DATA="$PREFIX/share/photopsia"
BIN="$PREFIX/bin"
CONF_DIR="$CONFIG_HOME/photopsia"
APPS="$PREFIX/share/applications"
CAVA_DIR="$CONFIG_HOME/cava"
REQUIRED=(cava gtk4 gtk4-layer-shell python python-gobject python-cairo)

ASSUME_YES=0; SKIP_DEPS=0; SKIP_TESTS=0
for a in "$@"; do
  case "$a" in
    -y|--yes) ASSUME_YES=1 ;;
    --no-deps) SKIP_DEPS=1 ;;
    --skip-tests) SKIP_TESTS=1 ;;
    --prefix=*) PREFIX="${a#--prefix=}"; DATA="$PREFIX/share/photopsia"; BIN="$PREFIX/bin"; APPS="$PREFIX/share/applications" ;;
    -h|--help) echo "usage: ./install.sh [--yes] [--no-deps] [--skip-tests] [--prefix=DIR]   (default prefix: ~/.local)"; exit 0 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done

b=$'\e[1m'; g=$'\e[32m'; y=$'\e[33m'; r=$'\e[31m'; n=$'\e[0m'
step() { echo; echo "${b}==> $*${n}"; }
ok()   { echo "  ${g}ok${n}   $*"; }
warn() { echo "  ${y}warn${n} $*"; }
die()  { echo "  ${r}FAIL${n} $*" >&2; exit 1; }
ask()  { (( ASSUME_YES )) && return 0; local a; read -r -p "$1 [Y/n] " a; [[ -z "$a" || "$a" =~ ^[Yy] ]]; }

[[ $EUID -ne 0 ]] || die "run this as your normal user, not root (it asks for sudo only to install packages)"
for f in bin/photopsia share/photopsia/photopsia.py share/photopsia/photopsia_core.py share/photopsia/photopsia.conf.default; do
  [[ -f "$SRC/$f" ]] || die "missing $SRC/$f; run install.sh from the unpacked photopsia folder"
done

step "1/7 Inspecting your system"
echo "  os:        $(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-unknown}")"
echo "  session:   type=${XDG_SESSION_TYPE:-?}  wayland=${WAYLAND_DISPLAY:-none}  hyprland=${HYPRLAND_INSTANCE_SIGNATURE:+yes}${HYPRLAND_INSTANCE_SIGNATURE:-no}"
command -v hyprctl >/dev/null && echo "  hyprland:  $(hyprctl version 2>/dev/null | head -n1)"
command -v nvidia-smi >/dev/null && echo "  gpu:       $(nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>/dev/null | head -n1)"
command -v cava >/dev/null && echo "  cava:      $(command -v cava)"
if [[ -d "$CAVA_DIR" ]]; then echo "  cava dir:  $CAVA_DIR ($(find "$CAVA_DIR" -type f | wc -l) files; will be left exactly as is)"; else warn "no $CAVA_DIR yet"; fi
[[ -f "$CAVA_DIR/config_base" ]] && ok "found your base config: $CAVA_DIR/config_base" || warn "$CAVA_DIR/config_base not found; PHOTOPSIA will fall back to ~/.config/cava/config or CAVA defaults"
if [[ -d "$DATA" ]]; then echo "  existing PHOTOPSIA install found; it will be updated (your config is kept)"; fi

step "2/7 Fingerprinting your CAVA configuration (to prove it stays untouched)"
SNAP="$(mktemp)"; trap 'rm -f "$SNAP"' EXIT
if [[ -d "$CAVA_DIR" ]]; then find "$CAVA_DIR" -type f -print0 | sort -z | xargs -0 -r sha256sum >"$SNAP"; fi
ok "$(wc -l <"$SNAP") file(s) fingerprinted"

step "3/7 Dependencies"
INSTALLED_BY_US=()
if (( SKIP_DEPS )); then
  warn "skipped (--no-deps)"
elif command -v pacman >/dev/null; then
  mapfile -t MISSING < <(pacman -T "${REQUIRED[@]}" 2>/dev/null || true)
  if (( ${#MISSING[@]} == 0 )); then
    ok "all present: ${REQUIRED[*]}"
  else
    echo "  missing: ${MISSING[*]}"
    if ask "  Install them with 'sudo pacman -S --needed ${MISSING[*]}'?"; then
      sudo pacman -S --needed "${MISSING[@]}"
      INSTALLED_BY_US=("${MISSING[@]}")
    else
      die "cannot continue without: ${MISSING[*]}"
    fi
  fi
else
  warn "pacman not found; make sure these are installed: ${REQUIRED[*]}"
fi
python3 - <<'PY' || die "python-gobject / GTK 4 / gtk4-layer-shell are not usable; install the packages above"
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Gsk", "4.0"); gi.require_version("Graphene", "1.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gtk, Gtk4LayerShell
assert (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 10), "GTK >= 4.10 required"
PY
ok "Python can load GTK 4 and gtk4-layer-shell"

step "4/7 Installing files (prefix: $PREFIX)"
install -d "$DATA" "$BIN" "$CONF_DIR" "$APPS"
# older versions linked ~/.local/bin/photopsia to a copy of the launcher; replace that cleanly
[[ -L "$BIN/photopsia" ]] && rm -f "$BIN/photopsia"
rm -f "$DATA/photopsia"
if [[ -e "$BIN/photopsia" ]] && ! grep -q 'PHOTOPSIA launcher' "$BIN/photopsia" 2>/dev/null; then die "$BIN/photopsia exists and is not PHOTOPSIA; refusing to overwrite it"; fi
install -m 755 "$SRC/bin/photopsia" "$BIN/photopsia"
install -m 755 "$SRC/share/photopsia/photopsia.py" "$DATA/photopsia.py"
install -m 644 "$SRC/share/photopsia/photopsia_core.py" "$SRC/share/photopsia/photopsia.conf.default" "$DATA/"
install -m 755 "$SRC/uninstall.sh" "$DATA/uninstall.sh"
[[ -f "$SRC/README.md" ]] && install -m 644 "$SRC/README.md" "$DATA/README.md"
[[ -f "$SRC/share/man/man1/photopsia.1" ]] && install -Dm644 "$SRC/share/man/man1/photopsia.1" "$PREFIX/share/man/man1/photopsia.1"
sed "s|^Exec=.*|Exec=$BIN/photopsia toggle|" "$SRC/share/applications/photopsia.desktop" >"$APPS/photopsia.desktop"
if (( ${#INSTALLED_BY_US[@]} )); then printf '%s\n' "${INSTALLED_BY_US[@]}" >>"$DATA/installed-packages.txt"; fi
if [[ ! -f "$CONF_DIR/photopsia.conf" ]]; then
  install -m 644 "$SRC/share/photopsia/photopsia.conf.default" "$CONF_DIR/photopsia.conf"; ok "created $CONF_DIR/photopsia.conf"
elif cmp -s "$SRC/share/photopsia/photopsia.conf.default" "$CONF_DIR/photopsia.conf"; then
  ok "your config already matches the current defaults"
else
  install -m 644 "$SRC/share/photopsia/photopsia.conf.default" "$CONF_DIR/photopsia.conf.new"
  warn "kept YOUR $CONF_DIR/photopsia.conf (it differs from the new defaults)."
  warn "new defaults saved as photopsia.conf.new. To adopt them: photopsia reset-config   (backs yours up first)"
fi
ok "installed to $DATA, launcher at $BIN/photopsia, desktop entry added"

step "5/7 Verifying your CAVA configuration is untouched"
if [[ -d "$CAVA_DIR" ]]; then
  AFTER="$(mktemp)"; find "$CAVA_DIR" -type f -print0 | sort -z | xargs -0 -r sha256sum >"$AFTER"
  if cmp -s "$SNAP" "$AFTER"; then ok "byte-for-byte identical (sha256 unchanged)"; else rm -f "$AFTER"; die "CAVA config changed, which must never happen. Please report this."; fi
  rm -f "$AFTER"
fi

step "6/7 Self-test: dependencies, CAVA config, and audio"
if (( SKIP_TESTS )); then warn "skipped (--skip-tests)"; else
  echo "  >> Start playing some music now; listening for 4 seconds."
  "$BIN/photopsia" doctor --seconds 4 || warn "doctor reported problems; see above"
fi

step "7/7 Rendering test"
if (( SKIP_TESTS )); then warn "skipped (--skip-tests)"
elif [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
  echo "  A synthetic animation will appear for 8 seconds. Check: transparent background, glow, smooth motion."
  if "$BIN/photopsia" test; then ok "rendering test ran without errors"; else warn "rendering test failed; run 'photopsia run --demo' to see the error"; fi
else
  warn "no Wayland session here; run 'photopsia test' from inside Hyprland"
fi

echo
echo "${b}PHOTOPSIA is installed.${n}"
case ":$PATH:" in *":$BIN:"*) ;; *) warn "$BIN is not in your PATH. Add it (e.g. in ~/.zshrc or ~/.bashrc): export PATH=\"\$HOME/.local/bin:\$PATH\"   (until then use: $BIN/photopsia)";; esac
cat <<EOF

  Launch / close (toggle):   ${b}photopsia${n}
  Other commands:            photopsia status | restart | test | doctor | config | hypr
  Tune the look:             photopsia config   (then: photopsia restart)
  Hyprland keybind snippets: photopsia hypr
  Outdated settings?         photopsia reset-config
  Uninstall cleanly:         $DATA/uninstall.sh
EOF

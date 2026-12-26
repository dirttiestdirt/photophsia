# PHOTOPSIA

**A glowing white audio visualizer for Wayland, powered by [CAVA](https://github.com/karlstav/cava).**
Transparent, GPU-blurred, and drawn straight onto your desktop (built and tuned for Arch Linux + Hyprland).

![PHOTOPSIA full-width](docs/preview-fullwidth.png)

* Bars are a soft white when quiet and climb to near-pure white as they rise; brightness follows height.
* A real GPU gaussian bloom plus a tight glow, with extra flares on sharp peaks and loud passages.
* Fully transparent surface: no black box, no background, click-through, never steals focus.
* Fast attack, gravity-style fall, optional peak caps, idle fade after a few seconds of silence (no redraws once settled).
* Reads your existing CAVA config (read-only): smoothing, EQ, sensitivity and audio source carry over. **Your CAVA setup is never modified.**
* One command to show or hide it, plus `doctor` and `test` commands for diagnosing problems.

![PHOTOPSIA compact](docs/preview-compact.png)

## Requirements

`cava`, `gtk4` (>= 4.10), `gtk4-layer-shell`, `python`, `python-gobject`, `python-cairo`,
and a compositor with the `wlr-layer-shell` protocol (Hyprland, Sway, river, ...).

Arch: `sudo pacman -S cava gtk4 gtk4-layer-shell python python-gobject python-cairo`

## Install

**Guided (recommended): per-user, no root except for pacman**

    git clone https://github.com/YOURNAME/photopsia && cd photopsia
    ./install.sh

It inspects your system, offers to install missing packages, fingerprints `~/.config/cava` before and after to prove it is
untouched, installs to `~/.local`, then runs an audio check and an 8 second render test.
Make sure `~/.local/bin` is in your `PATH`.

**Manual / system-wide**

    sudo make install PREFIX=/usr

**Arch package** (build locally, or from the AUR once published)

    makepkg -si          # uses the included PKGBUILD

## Use

    photopsia              # toggle: show if hidden, hide if running
    photopsia start        # background start; flags pass through, e.g. --layer top
    photopsia stop | restart | status
    photopsia test         # 8 s synthetic animation, no audio needed
    photopsia doctor       # dependencies, CAVA config, does audio reach CAVA?
    photopsia run          # foreground, logs in the terminal
    photopsia config       # edit ~/.config/photopsia/photopsia.conf
    photopsia reset-config # back up your config and restore the current defaults
    photopsia hypr         # optional Hyprland keybind / autostart / layer-rule snippets

See `man photopsia` for everything.

## Configuration (`~/.config/photopsia/photopsia.conf`)

| key | default | meaning |
|---|---|---|
| `fullwidth` | `true` | spread across the whole screen edge; `false` = compact centred block |
| `position` | `bottom` | `bottom`, `top` or `center` |
| `layer` | `bottom` | `bottom` = desktop widget behind windows; `top`/`overlay` = above windows |
| `margin` | `0` | px between the baseline and the screen edge |
| `monitor` | *(empty)* | connector such as `DP-1` (`hyprctl monitors`) |
| `bars` | `192` | number of bars (even); also what CAVA is asked for |
| `bar_width` / `bar_gap` | `3` / `7` | thickness; in fullwidth mode only the ratio matters |
| `height` | `300` | px height of a full-scale bar |
| `bloom`, `bloom_radius` | `1.0`, `1.0` | glow strength and spread (`bloom = 0` is cheapest) |
| `peak_caps`, `rounded`, `tint` | `true`, `true`, `0.35` | looks |
| `attack`, `fall` | `55`, `11` | motion feel |
| `idle_fade`, `idle_opacity` | `true`, `0.22` | dim after ~3 s of silence |
| `fps` | `0` | `0` = follow display refresh (vsync); or cap, e.g. `90` |
| `cava_base_config` | `~/.config/cava/config_base` | read-only source for smoothing/EQ/input |
| `renderer` | `ngl` | GTK renderer: `ngl`, `vulkan`, `cairo`, `auto` |

Apply changes with `photopsia restart`. After upgrading, `./install.sh` never overwrites your config; it writes
`photopsia.conf.new` instead. Adopt new defaults with `photopsia reset-config`.

## Hyprland

PHOTOPSIA never edits your Hyprland config. `photopsia hypr` prints keybind, autostart and `no_anim` layer-rule snippets for both
the older hyprlang config and the newer Lua config; the layer namespace is `photopsia`. Do not add a blur rule for it.

## How it works

1. Each launch writes `~/.cache/photopsia/cava.conf`: a copy of your CAVA base config with `[output]` set to raw ASCII on stdout,
   `bars` set to PHOTOPSIA's bar count and `[color]` removed.
2. A GTK4 + gtk4-layer-shell surface draws each frame from GSK render nodes: the bars form an alpha mask over one height-keyed
   gradient (so brightness depends on how high a bar reaches), above two GPU blur layers whose strength follows each bar's peak envelope.
3. CAVA is terminated with the app, even if the app is killed.

## Troubleshooting

* Nothing appears: `photopsia run` prints the error; `photopsia doctor` checks everything. With `layer = bottom`, a maximized window hides it; try `--layer top`.
* Looks old after updating: `photopsia reset-config` (your old file is backed up).
* Flat bars: `doctor` tells you whether CAVA hears audio. Set `[input] source` in your CAVA config if needed.
* Glitches on NVIDIA: set `renderer = cairo` (or `auto`) and `photopsia restart`.
* Lower resource use: `bloom = 0`, fewer `bars`, smaller `bloom_radius`, or `fps = 60`.
* Frame rate follows your display's refresh rate; a cap that does not divide it can judder.

## Uninstall

    ~/.local/share/photopsia/uninstall.sh [--purge]    # guided install
    sudo make uninstall PREFIX=/usr                    # system install
    sudo pacman -Rns photopsia                         # package

`--purge` also removes `~/.config/photopsia`. `~/.config/cava` is never touched.

## Development

    make check     # py_compile, bash -n, shellcheck
    photopsia run --demo --windowed    # try it in a normal window with a synthetic signal

## License

MIT, see [LICENSE](LICENSE).

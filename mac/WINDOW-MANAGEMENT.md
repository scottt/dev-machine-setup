# Mac Window Management

See `wm.brewfile`.
Requires: skhd (global hotkeys), yabai (tiling window manager), karabiner-elements (hot key remapper)

New Mac Hardware & OS Support: https://github.com/koekeishiya/yabai/issues/1035

## Installation
* [yabai: Installation Guide](https://github.com/koekeishiya/yabai/wiki/Installing-yabai-(latest-release)): `brew install koekeishiya/formulae/yabai`
* skhd: brew install koekeishiya/formulae/skhd

https://github.com/koekeishiya/skhd
https://github.com/koekeishiya/yabai/wiki/Configuration#configuration-file

## Configuration

### AltTab
* Mac Menu Bar -> AltTab Icon -> Preferences... -> Controls Tab -> Shortcut 1 -> "Hold `Command` key"

### Yabai and Skhd
* See `config/...`
* Install into `$HOME/.config/{yabai,skhd}/{yabai,skhd}rc`

## Workspace Movement with Hotkey

macOS does not natively let you assign arbitrary keys like Cmd + Shift + H directly to a Space switch, but remapping to the built-in Ctrl + 2 shortcut works.

Karabiner-elements is used to map `Cmd + Shift + h` to `Ctrl + 1` etc.
This repo also installs a LaunchAgent so `Karabiner-Elements` opens automatically at login.

### Switch Spaces

Karabiner maps these keys onto the built-in Mission Control desktop shortcuts:

* `Shift + Cmd + h` -> `Ctrl + 1` -> focus workspace 1
* `Shift + Cmd + j` -> `Ctrl + 2` -> focus workspace 2
* `Shift + Cmd + k` -> `Ctrl + 3` -> focus workspace 3
* `Shift + Cmd + l` -> `Ctrl + 4` -> focus workspace 4

`macos-workspace-hotkeys.py` sets the macOS Mission Control shortcuts themselves to `Ctrl + 1` through `Ctrl + 4`, and `config/karabiner-workspace-hotkeys.json` remaps the easier home-row keys onto those shortcuts.

### Move Focused Window

`skhd` binds the focused-window move actions directly to `yabai`:

* `Ctrl + Shift + Cmd + h` -> move focused window to workspace 1 and follow it
* `Ctrl + Shift + Cmd + j` -> move focused window to workspace 2 and follow it
* `Ctrl + Shift + Cmd + k` -> move focused window to workspace 3 and follow it
* `Ctrl + Shift + Cmd + l` -> move focused window to workspace 4 and follow it

Those bindings live in `config/skhdrc` and run:

* `yabai -m window --space N --focus` to send the focused window to space `N` and follow it in one command

## Caveat on Recent macOS Releases

The `yabai` command syntax above is correct, but cross-Space window moves depend on `yabai`'s scripting addition. On recent macOS releases, users have reported that `yabai -m window --space N` or `yabai -m window --space N --focus` can fail even when simpler `yabai` commands still work.

If that happens on your machine, treat it as an upstream `yabai` / macOS compatibility problem rather than a bad hotkey definition. In that case the practical alternative is to switch to a window manager such as AeroSpace, which avoids native macOS Spaces for its workspace model instead of relying on the same Space-moving API surface.

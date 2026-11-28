# CornerNote

A slim GTK quick-note app for Linux desktops and window managers — type and
save to your Obsidian vault, with a screen-edge overlay where supported.

![version](https://img.shields.io/github/v/release/ChecksMc/Cornernote-for-KDE-Plasma?include_prereleases)
![license](https://img.shields.io/github/license/ChecksMc/Cornernote-for-KDE-Plasma)
![platform](https://img.shields.io/badge/platform-Linux%20non--GNOME-blue)


## Features

- **Quick notes across desktops**: a slide-in overlay on layer-shell Wayland,
  an experimental X11 overlay, or a normal Wayland window opened by shortcut
- **Obsidian Markdown workflows**: save dated notes, append to existing files,
  choose vault folders, or leave the date off
- **History browser**: search the latest 500 vault notes and read their
  formatted contents without leaving the overlay
- **Markdown editing and preview**: format headings, bold, italic, and
  underline; preview lists, quotes, links, code, and other supported syntax
- **Appearance editor**: follow KDE or Pywal colors, choose built-in palettes,
  edit colors and fonts, or add a local image backdrop
- **Keyboard and display controls**: desktop-configured global shortcuts,
  size, and monitor, position, and stacking options where supported
- **Updates and recovery**: check or install fast-forward updates, opt into
  automatic updates, and restore the overlay after suspend/resume

> **Port in progress:** the existing Plasma Wayland integration is preserved.
> Other non-GNOME desktops and window managers are now targets through
> capability-based backends; the new paths need desktop testing. GNOME is
> outside the supported scope. The interface still uses GTK 3; the Qt port is
> planned. See the [compatibility matrix](#desktop-compatibility).


[![CornerNote demo](docs/showcase.gif)](docs/showcase.gif)

## Requirements

- A non-GNOME Linux desktop or window manager running X11 or Wayland
- Python 3.10 or newer, PyGObject, GTK 3, and Cairo
- Optional gtk-layer-shell for overlays on Wayland compositors that expose
  the layer-shell protocol
- An Obsidian vault writable by your user

`install.sh` detects APT, DNF, Pacman, or Zypper and installs missing system
dependencies with that package manager (using `sudo` when needed). On systems
with other package managers, install the equivalent packages manually first.
To install the core dependencies manually on Fedora:

```sh
sudo dnf install python3 python3-gobject python3-cairo gtk3
```

For the Wayland overlay, also install `gtk-layer-shell`. The installer tries
to install it on Wayland, but an unavailable optional package does not block
the normal-window fallback. X11 does not need gtk-layer-shell.

## Desktop compatibility

CornerNote selects a backend from the display GTK actually opens and, on
Wayland, probes layer-shell support. Desktop names are not an allowlist;
unknown non-GNOME window managers can use the available backend. GNOME and
GNOME session variants are excluded. Budgie remains a target, including
older sessions that advertise a GNOME compatibility token.

| Desktop / window manager | Display and backend | Behavior | Verification status |
| --- | --- | --- | --- |
| KDE Plasma 5.x / 6.x with KWin | Wayland, layer-shell | Existing edge overlay, monitor selection, stacking, and hover controls | Previously supported integration; preserved by regression tests |
| Other non-GNOME layer-shell compositors | Wayland, layer-shell | Same overlay requests; compositor policies can differ | Implemented; desktop testing required |
| Non-GNOME X11 desktops and WMs, including Xfce, MATE, Cinnamon, LXQt, Budgie, i3, and Openbox | X11 | Experimental edge overlay using window-manager placement and stacking hints | Implemented; desktop testing required |
| Other non-GNOME Wayland desktops and WMs, or sessions without the gtk-layer-shell binding | Wayland, normal window | Shortcut-driven show/hide; compositor manages the window | Implemented; desktop testing required |
| GNOME | X11 or Wayland | Outside supported scope | Intentionally excluded |

The new paths have automated policy, geometry, and fake-window API coverage,
plus isolated GTK widget tests on Broadway or Xvfb. These checks do not verify
real compositor protocols, panel stacking, focus policy, or every desktop in
the table. The table records implementation targets, not a claim that all
Linux desktops have been tested.

Sway is awaiting a manual session test. The
[contributor checklist](CONTRIBUTING.md#manual-sway-check) covers the remaining
overlay, focus, monitor, and suspend checks.

### X11 overlay

The X11 backend requests an undecorated utility window, fixed screen position,
all-workspace visibility, and above/below stacking hints. The window manager
can override these requests. With a tiling WM, add a floating rule for the
CornerNote window if its utility-window handling does not float it already.
Use the title `CornerNote` to identify it when configuring a rule.

Monitor positions with negative coordinates are supported. Collapsing moves
the window partly beyond the selected monitor, so the hidden area can appear
on an adjacent output. Use an outer edge of the entire desktop for a clean
collapsed tab. Layer-shell surfaces remain tied to their selected output.

On X11 the **Stacking** choices request below-window hints for `bottom`,
above-window hints only while expanded for `auto`, and above-window hints
throughout for `overlay`. Their relationship to panels, fullscreen windows,
and workspace rules depends on the WM.

### Normal Wayland window

If layer-shell or its binding is unavailable, CornerNote starts hidden. Run
`corner-note toggle` or use your configured global shortcut to open it, then
toggle again or close the window to hide it. Hiding preserves the current
draft and keeps the daemon running.

This fallback has no hover tab or slide animation. The compositor controls
position, monitor selection, and stacking, so the corresponding settings are
disabled; existing values are preserved for a later overlay session. Note
editing, History, appearance, settings, and saving remain available. Moving
the pointer away does not hide a normal window.

### Plasma panels and stacking

On KWin, the layer-shell **top** layer can share its stacking layer with
Plasma panels. The **bottom** layer stays below panels and regular windows;
there is no layer-shell level that is guaranteed to sit above app windows but
below panels. The **Stacking** setting (`"layer"` in the config) picks the
behavior:

| Setting | Config value | Open note | Collapsed tab |
| --- | --- | --- | --- |
| Below panels and windows *(default)* | `bottom` | behind panels and windows | behind panels and windows |
| Above panels while open | `auto` | above panels and windows | behind panels and windows |
| Always above panels | `overlay` | above panels and windows | above panels and windows |

If a panel sits on the same screen edge as the note, the collapsed tab is
hidden behind it with the default setting. Either set **Y offset** to the
panel's thickness (for example `44` for a top panel, `-44` for a bottom one)
so the tab peeks out just past the panel, or choose **Always above panels**.
The default also puts the note behind regular app windows. Choose **Above
panels while open** to keep it above app windows while expanded.

KWin's `wlr-layer-shell` implementation has known quirks, and behavior may
differ between Plasma 5.x and 6.x. Check the [KDE bug tracker query for
`wlr-layer-shell`](https://bugs.kde.org/buglist.cgi?quicksearch=wlr-layer-shell)
for the current status.

**Krohnkite workaround:** Set CornerNote's **Stacking** mode to **Always above
panels** (`overlay`).

## Install

```sh
git clone --depth 1 https://github.com/ChecksMc/Cornernote-for-KDE-Plasma.git
cd Cornernote-for-KDE-Plasma
./install.sh
```

A shallow clone (`--depth 1`) skips old revisions of the README demo GIF and
still works with the built-in updater.

The installer installs missing dependencies when it recognizes your package
manager, creates a user-level launcher, and preserves existing settings. It
copies `config.example.json` to `~/.config/cornernote/config.json` only if no
config exists.

It enables a systemd user service when `graphical-session.target` is active
and the user manager has the current display environment, including an
explicit `XAUTHORITY` on X11. Otherwise it creates an XDG login-autostart entry.
Follow the printed start command:
`systemctl --user start cornernote` for the service, or
`~/.local/bin/cornernote-daemon` for autostart. With a standalone WM that does
not process XDG autostart, add the latter command to its startup configuration.
Installation never restarts a running daemon or discards its draft. The daemon
uses the current checkout, so keep this repository in place after installing.

Remove the service and launchers with `./uninstall.sh`. This preserves your
settings by default; use `./uninstall.sh --purge-config` to delete them too.

Use `corner-note toggle` to open or close CornerNote. Bind that command in
your desktop's global-shortcut settings or your WM's keybinding configuration,
with a shortcut such as Meta+N or F12. On KDE, open **System Settings →
Shortcuts → Add New → Command or URL**. CornerNote does not register or replace
global keybindings automatically.

## Updates

Open settings and expand **Updates**. Choose **Check for updates**, then
**Install update** when a newer revision is available. Checks and installation
run in the background so the editor stays responsive.

To enable automatic installation, select **Install updates automatically** and
click **Save settings**. This saves `"auto_update": true` in the config and
checks immediately, on subsequent daemon starts, and every six hours while
the daemon runs. Available updates are installed automatically. The setting is
off by default; no background network checks run while it is disabled. Manual
checks remain available.

The command-line client can also check and install updates while the daemon
is stopped:

```sh
corner-note check-update
corner-note update
```

Updates require Git and a CornerNote Git checkout on a branch with a configured
upstream. The updater fetches that branch's upstream and installs only a
fast-forward update. Installation refuses local changes, untracked files,
local commits ahead of upstream, divergent history, or an unfinished Git
operation. It never forces a reset and does not edit settings or vault files
outside the checkout. ZIP installations cannot use the built-in updater;
download the latest source and rerun `install.sh`, or switch to a Git clone.

After installation, CornerNote keeps running with your current draft. To use
the new version, save your note, then restart the daemon:

```sh
systemctl --user restart cornernote
```

For login-autostart installations, save your note, then log out and back
in. Updates never restart the daemon automatically; restarting clears any
unsaved in-memory draft.

## Use

- With an overlay backend, hover the exposed paper tab to open it. Moving the
  pointer away collapses it. In the normal-window fallback, use your shortcut.
- Press Meta+N (or your configured shortcut) to open and focus the note. The
  shortcut toggles the forced-open state.
- Enter in the title field moves focus to the note body.
- Submit normally to append a dated heading and draft to the configured
  quick-notes file. To append to another Markdown file, enter its path as the
  title or enable **Append mode**. A title ending in `.md` automatically
  selects append mode. Relative append paths resolve inside the configured
  vault; absolute `.md` paths are also accepted.
- Choose **No date** to omit the date from the saved heading. Typing `none` in
  the date field does the same. Custom dates such as `tomorrow` or `14.10` are
  still supported.
- Ctrl+Enter submits using the active mode.
- Ctrl+D toggles between a date and no date. Ctrl+Shift+D opens the date menu.
- Ctrl+Shift+A toggles append mode. Ctrl+Shift+F opens a Markdown-only picker
  to search for and append to an existing note in the vault.
- Ctrl+S toggles settings. The gear button also closes settings and returns to
  the editor. Settings collapse when the pointer leaves an overlay; normal
  windows stay open.
- **History** (Ctrl+H) browses the vault's latest 500 Markdown files, newest
  first. Search by filename or relative path, then select a file to read its
  formatted contents, including all appended entries. **Refresh** rescans the
  vault. Escape returns from a file to the list, then to your draft; the
  **Draft** button or Ctrl+H also returns to the editor. Browsing preserves
  unfinished text and submission options, and works across restarts.
- In the note body, Ctrl+1 inserts a level-one heading, Ctrl+B wraps text in
  bold markers, Ctrl+I wraps text in italic markers, and Ctrl+U wraps text in
  an HTML underline tag. The H1/B/I/U toolbar applies the same formatting.
  Headings, bold, italic, and underline appear styled while editing. Choose
  **Preview** (Ctrl+P) for a rendered view with the Markdown markers hidden;
  toggle it again to keep editing. Saving always preserves the Markdown.
  Preview also renders lists, quotes, links, strikethrough, and fenced/inline
  code. Other HTML and unsupported Markdown stay as text.
- Escape opens an inline discard confirmation. Confirm with Y/Yes or cancel
  with N/No/Escape.
- The gear button toggles between the editor and settings for the vault,
  filename/date format, timing, tab peek, appearance, and updates. Appearance
  changes are saved with **Apply style**; **Save settings** saves the other
  settings and returns to the editor.

Collapsing an overlay or hiding the window never clears a draft. A draft is
cleared only after a successful write or a confirmed discard. Write failures
remain visible in the app and preserve the text for retry.

## Configuration

Open the overlay and press the gear button for the in-app settings page, or
edit `${XDG_CONFIG_HOME:-~/.config}/cornernote/config.json` (normally
`~/.config/cornernote/config.json`). If `CORNERNOTE_CONFIG` is set, that file
is used instead. Settings are written atomically. The full template and
defaults are in [`config.example.json`](config.example.json). `note_filename` supports
`{date}` and `{title}` substitutions, for example `QuickNotes.md` or
`{date}.md`. Date tags accept `today`, `tomorrow`, weekday names, `in N days`,
and common numeric date forms. Position uses `position_horizontal` and
`position_vertical` (`left`/`center`/`right` and `top`/`center`/`bottom`);
`offset_x` and `offset_y` tune that reference point in pixels. Positive X
moves right and positive Y moves down. For top and bottom positions, the
outward Y offset is limited by the idle tab size so at least one pixel remains
visible when the note is collapsed. `monitor` selects `primary` or a
connected screen by its zero-based GDK display index; the settings page labels
each screen with its manufacturer, model, resolution, and desktop position,
truncating long labels with an ellipsis to keep the overlay width fixed.
Position, monitor, stacking, and animation controls require an overlay backend;
unavailable controls preserve their saved values in normal-window sessions.
The settings page also includes a folder chooser; under Plasma, GTK uses the
available KDE file chooser portal.

The default vault path is `~/Documents`. Change it in settings to the root of
your own Obsidian vault before saving notes.

Settings are grouped into display and position, vault and files, animation,
appearance, and updates sections. Expand **Appearance and style** to open the
embedded editor. It previews the style and offers Plasma colors, Pywal colors, ten
built-in palettes, editable custom colors (paper, text, accent, borders, editor
surface, buttons, and button text), installed font families and font size, a
local image backdrop, and rounded paper corners. With Plasma colors, buttons
follow the color scheme's button colors; built-in palettes use the editor
surface color. The **Submit** and **Save** buttons always use the accent
color. Configs saved before button colors existed keep their custom palette and
gain matching button colors automatically. The selected style is
saved to `config.json` and applied to the overlay. By default, colors follow
Plasma's `kdeglobals` palette, which CornerNote watches for changes. When that
palette is unavailable, CornerNote tries Pywal, then the configured built-in
fallback palette. Choose a built-in or custom palette to set colors
independently of Plasma. Text contrast is corrected when a selected palette
would make note text hard to read. Settings also include independent note
width and height controls. The configured dimensions stay fixed when fonts
change; smaller notes scroll to
keep oversized controls accessible. Applying a style or saving dimensions
resizes the current overlay immediately, without restarting the daemon.
The hide delay and slide duration are adjustable; defaults are 700 ms and 320 ms.

## Files

- `src/main.py` — GTK frontend and Linux application assembly
- `src/desktop.py` — layer-shell, X11, and normal-window GTK integrations
- `src/desktop_contract.py` — window backend interface and capability data
- `src/desktop_policy.py` — display capability selection and placement geometry
- `src/session_policy.py` — current Linux desktop support restriction
- `src/host_contract.py`, `src/linux_glib.py` — lifecycle interfaces and Linux
  logind/signal adapters with explicit cleanup
- `src/state.py` — draft buffer and note interaction state machine
- `src/note_service.py` — shared draft submission and successful-write reset
- `src/config.py` — defaults, validation, migrations, and atomic configuration
- `src/paths.py` — injectable path interface and existing Linux path rules
- `src/palette.py` — built-in/custom palettes and optional Plasma/Pywal readers
- `src/style.py` — GTK CSS and compatibility exports for older imports
- `src/settings_view.py` — settings controls, monitor choices, and vault folder picker
- `src/style_editor.py` — standalone appearance editor and live preview
- `src/ipc_protocol.py` — shared command dispatch and transport interface
- `src/ipc.py` — Unix socket transport and CLI client
- `src/ipc_glib.py` — GLib watch adapter with owned transport cleanup
- `src/obsidian.py` — safe Markdown path selection and append writer
- `src/markdown_render.py` — Markdown text and formatting ranges
- `src/markdown_view.py` — GTK formatting for the editor and rendered views
- `src/history.py` — saved vault note discovery and bounded read-only loading
- `src/history_view.py` — searchable saved-note browser and formatted viewer
- `src/updater.py` — Git upstream checks and fast-forward-only source updates
- `src/update_view.py` — manual update controls and opt-in automatic installation
- `corner-note` — IPC command-line client and standalone update commands
- `install.sh` — multi-distro dependency and user installation
- `uninstall.sh` — removes startup entries and launchers, optionally config
- `packaging/bundle.py` — builds a distributable `CornerNote.zip` (sources
  only; no docs media)

Configuration, note submission, window management, paths, local commands, and
session lifecycle now have separate modules or interfaces. A future frontend
or host can reuse the note core and supply its own adapters. This prepares
for later GNOME or Windows work; neither is enabled or supported by the
shipped Linux entry point. See the
[architecture guide](CONTRIBUTING.md#architecture-and-new-hosts).

## Development and troubleshooting

Run `python3 src/main.py` from the checkout to see errors in a terminal. In a
second terminal use `./corner-note toggle`. Inspect service logs with
`journalctl --user -u cornernote -f`. The socket defaults to
`$XDG_RUNTIME_DIR/cornernote.sock`, which is private to the login session.

With the layer-shell backend and **Above panels while open** (`auto`) stacking,
the note moves to the overlay layer after it finishes sliding open and back
to the bottom layer as soon as it starts to collapse. The default **Below
panels and windows** mode stays below both throughout. See
[Plasma panels and stacking](#plasma-panels-and-stacking). Fullscreen handling
depends on the compositor's layer-shell policy; the app does not poll KWin
state.

CornerNote listens for systemd-logind sleep and wake notifications. On resume,
the layer-shell backend recreates its surface and the X11 backend reapplies
placement, keeping the in-memory draft intact. The normal-window backend
leaves window management to the compositor. If the system bus is unavailable,
the app continues to run but cannot perform this resume recovery.

## Roadmap / Known Limitations

GTK 3 is in maintenance mode. The [full roadmap](roadmap.md) moves CornerNote
to Qt and grows desktop support through tested platform integrations. The
first v2.0.0 increment separates window management from the GTK interface,
adds the experimental X11 backend and managed Wayland fallback, and broadens
installation beyond KDE. A second increment separates configuration, note
submission, transport, path policy, and Linux lifecycle adapters from their
consumers. The Qt interface port and real-desktop verification remain to be
done. Current support remains limited to non-GNOME Linux sessions.

- **v2.0.0 — Qt and cross-desktop foundations:** port the current KDE interface
  to Qt, separate desktop/compositor-specific behavior from the core app, and
  publish a support matrix for tested desktop and window-manager combinations.
  Add combinations incrementally; a Qt port by itself does not guarantee that
  every compositor supports CornerNote's overlay behavior.
- **v2.1.0 — Draft tabs and recovery:** keep multiple independent drafts open
  and switch between them. Add local autosave and recovery so drafts survive
  restarts and crashes without silently writing unfinished text into the vault.
- **v3.0.0 — Edit saved files from History:** turn the read-only history view
  into an editor for existing Markdown files, with explicit saves and safeguards
  for files changed outside CornerNote.
- **v3.1.0 — Autosave edited files:** extend autosave to edits of saved vault
  notes, building on the file-editing workflow introduced in v3.0.0.
- **v4.0.0 — Optional Focus mode:** add a focus timer in the top bar, a
  lightweight to-do list, and a compact calendar view for dated tasks.
- **v4.1.0 — Focus integrations and polish:** add optional IPC controls and
  platform-supported keep-awake behavior, then refine the Focus workflow.

## Known Issues

**Overlay disappears after suspend/resume**
On some systems the layer-shell surface is not automatically recreated after
waking from suspend. The service continues running normally but the overlay
is no longer visible. Workaround until this is resolved:

```bash
    systemctl --user restart cornernote
```

This is a Wayland compositor surface lifecycle issue and may affect other
layer-shell applications on the same setup. Multi-monitor and hybrid GPU
configurations appear more likely to trigger it.


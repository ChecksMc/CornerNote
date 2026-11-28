# Unreleased

## Added

- The first v2.0.0 portability increment separates GTK window management from
  session policy and placement. The existing Plasma Wayland overlay remains
  available, and other Linux desktops select a backend from actual display
  and layer-shell capabilities.
- An experimental X11 edge overlay with monitor placement and window-manager
  stacking hints. Tiling WMs may need a floating rule; use an outer desktop
  edge to avoid exposing the hidden portion on an adjacent monitor.
- A normal-window Wayland fallback when layer-shell or its binding is absent.
  It starts hidden and opens/closes with `corner-note toggle`; hiding retains
  the draft. Unsupported overlay settings are disabled with saved values
  preserved.
- A README compatibility matrix that distinguishes the existing Plasma
  integration from new, unverified desktop targets. Automated policy,
  fake-window, isolated GTK, and installer tests cover the new paths.
- Shared configuration and palette modules, an injectable path interface with
  existing Linux behavior, and a toolkit-independent draft submission service.
- Window/lifecycle contracts and separate command protocol, Unix transport,
  GLib watch, and Linux logind/signal adapters. Platform details stay outside
  the shared note workflow.
- GNOME normal-window integration on Wayland and X11, with decorations,
  draft-preserving close/hide, and retained settings for unavailable overlay
  controls. The installer accepts GNOME and skips layer-shell there.
- `corner-note show` presents an existing note. `corner-note launch` starts
  the daemon if needed and then shows it; app-menu launchers use this command
  so opening an already-visible note keeps it open.
- A managed-window **Quit** action with inline confirmation for nonempty
  drafts. Cancelling preserves the draft; titlebar close still hides.
- Experimental Windows integration: GTK Win32 normal window, Windows user
  paths, authenticated loopback command transport, GTK-thread dispatch, and
  per-user PowerShell setup for MSYS2 UCRT64 with optional Startup.

## Changed

- Windows History uses native file-handle validation instead of Unix-only
  directory descriptors. Windows device names and alternate file streams are
  rejected before saving, preserving the draft on invalid destinations.
- Installation accepts X11 and Wayland sessions, makes
  gtk-layer-shell optional, and uses a graphical-session service only when
  the user manager has the current display environment. XDG autostart and
  manual WM startup instructions cover other sessions.
- Global shortcut instructions use `launch` to start/show or `toggle` to
  change a running daemon's visibility through the desktop or WM's own
  configuration. No global keybindings are installed.

## Limitations

- The interface still uses GTK 3. The Qt port and verification on additional
  real desktops and WMs remain open v2.0.0 work.
- Native GNOME, Sway, and Windows session tests remain pending. Windows is
  experimental and requires an existing MSYS2 UCRT64 runtime.
- Normal windows have no hover tab or slide animation; the desktop
  controls placement, output selection, and stacking. X11 hints can be
  overridden by the WM.
- Windows power-event notifications are not implemented; its managed window
  does not need layer-surface recreation.

# v1.1.0 - 19-11-2026

## Fixed

- The default **Stacking** mode (`"layer"`) keeps the note below Plasma panels
  and regular windows. **Above panels while open** and **Always above panels**
  remain available as options. Older saved `"top"` values are migrated to the
  corrected `"bottom"` layer.
- Buttons now follow the note's colors instead of the system GTK theme. Custom
  palettes gain **Buttons** and **Button text** colors (#12); Plasma colors use
  the scheme's button colors. Existing custom palettes are kept.
- The README demo GIF was reduced from 13 MB to under 4 MB, and the `docs/`
  folder is excluded from GitHub source archives and the release ZIP (#11).
- The installer quotes paths containing spaces, no longer changes file modes
  Git tracks (which blocked the built-in updater), and reminds you to restart
  an already-running service.

## Added

- An **Updates** settings section with manual checks and installation, plus
  opt-in automatic installation at startup and every six hours. Automatic
  updates are off by default and enabled with **Save settings**. The
  `corner-note check-update` and `corner-note update` commands also work while
  the daemon is stopped. Updates use the current Git branch's configured
  upstream, require a clean checkout, and only fast-forward. The daemon keeps
  running after installation so a draft can be saved before restarting.
- Headless updater regressions using local Git remotes and optional isolated
  GTK update tests; see [CONTRIBUTING.md](CONTRIBUTING.md).

## Limitations

- Built-in updates require Git and a source checkout with a configured upstream;
  ZIP installations need a fresh download and reinstall. Local changes,
  untracked files, or local/divergent commits must be resolved before updating.

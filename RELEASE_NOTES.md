# Unreleased

Target checkpoint: experimental **v2.1.0rc1** for the installer and portability
release candidate. GTK 3 is still in use and the Qt port remains open; draft
tabs and recovery remain the v2.1.0 product milestone after this packaging
checkpoint.

## Verification

- User-confirmed Fedora Wayland operation on Sway and Niri with the same
  existing installation.
- GNOME was reported to behave as expected; session type and version were
  not specified. The Shell top-bar popup was also confirmed to work; the
  subsequent input refinements await native retesting.
- Windows manual testing is pending. The reported native CI failures have
  source fixes and need a native rerun; X11 overlays, Hyprland, and other
  untested targets remain unverified.

## Added

- A packaging refactor with small repository-root entry scripts and reusable
  Linux/Windows implementations under `packaging/`.
- A Linux installer that detects the distribution, package manager, desktop,
  and X11/Wayland session; prints required and optional package commands before
  requesting sudo; and keeps configuration, startup integration, and optional
  GNOME Shell extension installation in the user's context.
- A Windows PowerShell installer whose Inno Setup executable invokes the same
  per-user installation logic. The executable intentionally uses an existing
  MSYS2 UCRT64 Python/GTK runtime rather than bundling a duplicate native
  runtime; missing-runtime instructions are shown before any user files change.

- An experimental GNOME Shell extension (targets Shell 45–51) with a top-bar
  note icon and native Markdown quick-note popup. It uses existing vault
  settings through a GTK-independent JSON bridge, keeps drafts when hidden,
  supports Ctrl+Enter save and optional dates, and opens the full editor for
  History/settings. Includes a per-user installer and isolated interaction
  checks; live Shell verification remains pending. Popup drafts stay in memory
  and do not survive logout or a Shell restart.
- Native Windows CI smoke tests for the real PowerShell helper and setup
  executable: install, shortcuts/wrappers, GTK launch, reinstall, startup
  changes, uninstall, and retained settings/notes. These require a disposable
  Windows test account; native results remain pending.
- `/MSYS2ROOT` and `/AUTOSTART=keep|enable|disable` setup options for unattended
  Windows installation, including validation of invalid startup choices.
- A per-user `CornerNote-Setup.exe` for Windows, built with Inno Setup and
  published by Windows CI with a SHA-256 checksum. It installs the application
  into local app data, validates the selected MSYS2 UCRT64 runtime, preserves
  startup preferences, and registers a Windows uninstaller.
- The first portability increment separates GTK window management from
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
- **Start at login** with a separate **Apply startup** action and
  `corner-note autostart status|enable|disable`. Changes update installed
  startup entries and save a preference without stopping the current daemon.
  Reinstallations respect the preference; Linux provides
  `--no-autostart`/`--autostart`, and Windows provides
  `-NoAutostart`/`-Autostart`. Manually configured WM startup commands remain
  under the user's control.

## Changed

- The GNOME popup has a larger, top-aligned writing area, wraps long links,
  scrolls to the caret, provides native copy/paste menus, and restores the last
  focused field. Removed the Hide button; Escape, the top-bar icon, and outside
  clicks still close the popup while retaining the draft.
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

## Fixed

- Windows setup now suppresses its custom invalid-runtime dialog during an
  unattended installation and exits instead of waiting for an invisible OK
  click. Native shortcut checks accept equivalent Windows/MSYS2 slash styles;
  invalid setup options must fail within 30 seconds with the expected reason.
- Windows runtime checks and installed launchers select `GDK_BACKEND=win32`,
  so an inherited X11/Wayland backend from a shell cannot prevent native launch.
- Windows path expansion no longer resolves a home/runtime directory for
  unrelated variables. Atomic-save tests compare file identity rather than
  alternate path spellings from MSYS2.
- Windows local IPC holds a lifetime ownership lock. Abandoned endpoints can
  be reclaimed even when Windows reports a connection timeout; a live daemon
  or an uncertain legacy endpoint is left intact.

## Limitations

- The interface still uses GTK 3. The Qt port and verification on additional
  real desktops and WMs remain open work.
- Windows remains experimental and requires an existing MSYS2 UCRT64 runtime;
  the setup executable is unsigned, and manual verification remains open.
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

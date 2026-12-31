# CornerNote Roadmap

This document expands the release roadmap summarized in `README.md`. It covers
the Qt migration, desktop support, note workflows, and the planned Focus mode.
Keep the release milestones and their order aligned between both documents.

## v2.0.0 — Qt and cross-desktop foundations

CornerNote currently uses GTK 3 with separate window-management backends for
layer-shell Wayland, experimental X11 overlays, GNOME normal windows on
Wayland/X11, an experimental GNOME Shell top-bar popup, and experimental
Windows normal windows.
The Qt port and wider desktop support are related work, but a toolkit change
alone cannot provide the same overlay behavior on every compositor. GNOME is
a priority target through its Shell popup and normal-window workflow; Windows now has an
experimental host integration alongside Linux desktops and window managers.

- Port the current KDE interface to Qt while preserving the quick-note
  workflow, keyboard controls, settings, themes, and Obsidian file behavior.
- Separate note state, persistence, configuration, and other core behavior
  from desktop-specific window management and UI code.
- Add platform integrations for overlay placement, stacking, global shortcut
  setup, startup, monitor selection, and theme or portal behavior where each
  desktop supports them.
- Publish a compatibility matrix of tested desktop and window-manager
  combinations. Maintain KDE behavior and add combinations incrementally as
  their integrations are implemented and verified.
- Keep a usable fallback where an environment lacks a layer-shell style
  overlay. Describe which behaviors the fallback supports.
- Preserve existing configuration values and migrate settings safely when
  defaults or platform-specific options change.

### First portability increment — implemented, verification in progress

- Extracted GTK window management into layer-shell, X11, and normal-window
  backends, with toolkit-independent session policy, capability selection,
  and placement geometry available for the future Qt interface.
- Preserved the existing Plasma overlay and configuration values. Backend
  selection probes the actual GDK display and layer-shell availability rather
  than requiring a KDE desktop name.
- Added an experimental X11 edge overlay using window-manager hints for
  placement and stacking. Floating rules and an outer desktop edge may be
  needed, depending on the WM and monitor layout.
- Added a normal Wayland window when layer-shell is unavailable. It starts
  hidden and uses the existing toggle command to show or hide the draft;
  hover, edge placement, monitor selection, and stacking are unavailable.
  Disabled settings retain their existing values.
- Broadened installation to X11 and Wayland sessions, made
  gtk-layer-shell optional, and added startup selection for graphical-session
  services, XDG autostart, and standalone WM startup instructions.
- Published the [implementation and verification matrix](README.md#desktop-compatibility).
  Automated coverage uses pure policy tests, fake window APIs, and isolated
  GTK displays. Other real desktops and WMs still require verification; this
  increment does not claim universal desktop compatibility.

### Second modularization increment — implemented

- Separated configuration persistence, palette data/readers, and GTK CSS.
  Injected path policy now exposes the existing Linux defaults through
  `PathProvider` and `LinuxPaths`; synthetic providers test the boundary
  independently of Linux-specific expansion.
- Extracted shared draft submission so frontends reuse the existing writers
  and clear drafts only after a successful write.
- Defined window and lifecycle interfaces, including backend-owned focus and
  subscriptions with explicit cleanup. Display capability selection is
  separate from desktop identification and host behavior.
- Separated command dispatch and the server interface from Unix socket
  transport and GLib watches. Moved logind and Unix signal handling into a
  Linux lifecycle adapter. The GTK entry point assembles these integrations.
- Added a [contributor architecture guide](CONTRIBUTING.md#architecture-and-new-hosts)
  for supplying future frontend, window, path, transport, and lifecycle
  adapters. The GNOME and Windows integrations below now use these boundaries.

### GNOME and Windows increment — implemented, verification in progress

- Added a dedicated GNOME managed window on Wayland and X11, with decorations,
  normal desktop placement, and draft-preserving close/hide. Overlay controls
  are disabled with their values retained. Linux installation accepts GNOME
  and skips the optional layer-shell dependency there.
- Added an optional GNOME Shell extension targeting Shell 45–51. A top-bar
  icon opens a native quick-note popup with Markdown, date, Ctrl+Enter save,
  draft-preserving hide, and a full-editor launcher. A GTK-independent JSON
  bridge reuses the configured vault and shared note writer. Installation is
  per-user. A headless Shell 50 Wayland session verified multiline input,
  scrolling, draft retention on hide, and saving with Ctrl+Enter. Popup drafts
  do not survive a Shell restart.
- Added `show` and start-or-show `launch` commands. App-menu and Start-menu
  launchers open the existing note or start the daemon first. Repeated launch
  keeps a visible note open; `toggle` retains its existing behavior.
- Added a managed-window **Quit** action with draft confirmation, separate
  from titlebar close/hide.
- Added an experimental GTK Win32 backend, Windows application-data paths,
  authenticated local command transport, GTK-thread dispatch, and per-user
  MSYS2 UCRT64 PowerShell installation/removal. Optional startup remains
  explicit. Installation preserves existing settings and running drafts.
- Documented GNOME shortcut setup and Windows runtime/install steps. User
  feedback confirms GNOME behaves as expected; its version and session type
  were not specified. Fedora Wayland Sway and Niri were confirmed using the
  same existing installation.
- Windows manual testing is pending. The reported native CI failures have
  source fixes and need a native rerun. X11 overlays, Hyprland, and other
  untested combinations remain unverified; automated checks do not establish
  native desktop behavior.
- Windows launchers explicitly choose the Win32 display backend. Setup accepts
  `/MSYS2ROOT` and `/AUTOSTART=keep|enable|disable` for repeatable unattended
  testing. CI now runs native install, real GTK launch, reinstall, startup,
  and removal smoke checks against both the PowerShell helper and built setup;
  their native runner result remains to be recorded.
- Added an independent **Start at login / Apply startup** control and
  `corner-note autostart status|enable|disable`. Installed service, XDG entry,
  or Windows Startup changes preserve the running daemon and save preferences
  for reinstalls. Linux `--no-autostart`/`--autostart` and Windows
  `-NoAutostart`/`-Autostart` provide explicit installer choices.

### Experimental v2.1.0rc1 checkpoint — installer and portability release candidate

- Keep the candidate's GTK implementation explicit. The Qt interface port is
  still open; this checkpoint does not complete that part of the v2.0.0 goal.
- Refactor Linux and Windows installation around reusable implementations under
  `packaging/`, while keeping small repository-root entry scripts for users.
- Let the Linux installer detect the distribution, desktop, and display type;
  show required package commands before using sudo; keep user configuration,
  startup integration, and the optional GNOME Shell extension unprivileged.
- Make the PowerShell helper and the Inno Setup executable call the same
  per-user installation logic. The setup executable intentionally validates an
  existing MSYS2 UCRT64 Python/GTK runtime instead of bundling a second native
  runtime into every release.
- Treat this as a packaging/release checkpoint. The v2.1.0 product milestone
  below remains draft tabs and recovery, with explicit Submit behavior retained
  for vault writes.

## v2.1.0 — Draft tabs and recovery

- The full editor supports independent drafts. Ctrl+T opens a tab, Ctrl+Tab
  and Ctrl+Shift+Tab cycle through them, and Ctrl+W closes the selected tab
  after confirmation if it has edits.
- Each draft retains its title, Markdown, date, folder, and append mode across
  tab switches, History, and Settings. Selection and preview are per-tab during
  the session. The planned Focus page must preserve these drafts too.
- Local recovery snapshots restore draft order, submission options, and the
  selected tab after a restart. Only explicit Submit writes to the vault.
  Failed submissions preserve the active draft. Successful submissions and
  confirmed discards remove that draft from recovery.
- Verify recovery on native desktops, including forced termination, unavailable
  storage, and restarting with a disconnected vault.

## v3.0.0 — Edit saved files from History

- Turn History from a read-only browser into a way to edit existing Markdown
  files in the configured vault.
- Provide explicit Save and Cancel actions, a visible unsaved-changes state,
  and a clear return path to the note draft and History list.
- Keep edits within the configured vault and apply the same path and symlink
  protections used by History reads.
- Detect when a file changes outside CornerNote after it was opened. Prevent a
  silent overwrite and offer a clear reload or conflict-resolution path.
- Preserve Markdown source text when switching between edit and preview.

## v3.1.0 — Autosave edited files

- Extend autosave to edits of saved vault notes after the explicit editing
  workflow from v3.0.0 is established.
- Use delayed saves so normal typing does not write on every keystroke.
- Write safely and atomically where possible, and retain external-change
  detection so autosave cannot silently replace newer edits from another app.
- Make save state visible and provide recovery for interrupted or failed saves.
- Keep autosave preferences separate from the explicit Submit behavior used
  for quick notes.

## v4.0.0 — Optional Focus mode

Focus mode is a compact workspace for a focus/break timer, a lightweight task
list, and a calendar view for dated tasks. It should complement CornerNote's
quick-note workflow and remain optional.

### Screen and navigation

- Add a Focus page within the existing CornerNote window; keep one app window
  and preserve the quick-note editor as a separate page.
- Provide clear Note, Focus, and History navigation. Switching pages preserves
  note drafts, task state, and the running timer.
- Put the current phase and large countdown at the top, with the focus topic,
  tasks, duration presets, timer controls, and compact calendar or agenda below.
- Reuse the user's theme, font, sizing, and monitor settings. Design for the
  supported desktop matrix instead of fixed screen coordinates or dimensions.
- Keep the timer running when the user switches pages or collapses the overlay.
  Define Focus-session recovery separately from draft autosave: persist the
  active phase and deadline, then offer a clear resume, pause, or reset choice
  when CornerNote restarts.

### Timer behavior

- Support focus, short break, long break, paused, ready, and idle states.
  Track completed focus cycles and offer a long break after a configurable
  number of cycles.
- Include common presets such as 25/5, 45/10, and 50/10, plus custom durations.
  Support start, pause/resume, skip, reset, and a focus-topic label.
- Calculate remaining time from a deadline so display refreshes do not
  accumulate drift. Run a recurring UI update only while a countdown is active;
  idle and paused states need no recurring timer.
- Leave automatic start of the next phase off by default.
- On phase completion, use the standard desktop notification path and optionally
  play a configurable sound. Let users turn notifications and sound off
  independently where supported.
- Show a compact timer indicator outside the Focus page where the target UI and
  compositor support it without changing the existing collapsed-overlay
  behavior.

### Tasks and calendar

- Provide a lightweight task list with completion state and optional due dates.
  Let the user select one task or topic for the current focus session.
- Add a compact month or date navigator and show the tasks due on the selected
  day. Keep this as an agenda aid rather than a full calendar or event-sync
  client.
- Store CornerNote-managed tasks in CornerNote's own user data. Offer an
  optional read-only import from a user-selected Markdown checklist in the
  configured vault. Parse open `- [ ]` items and useful headings or due dates;
  never modify an imported task file.
- Keep import optional so the task list and timer work without an Obsidian vault
  or Markdown source. Missing or unreadable task sources must not block the
  timer or local task list.

### Settings and desktop behavior

- Add backward-compatible settings for focus and break lengths, long-break
  cycle count, task source, sound and notification preferences, and the compact
  timer indicator.
- Keep task and timer state independent of the UI toolkit and desktop backend.
  Unsupported overlay or notification features should not disable the timer or
  local task list.
- Defer keep-awake support until the platform integrations expose a reliable
  capability. Make it opt-in and release any inhibition on pause, break, reset,
  app shutdown, or loss of the owning session.
- Do not require desktop-specific shell commands, status-bar signals, or
  unrelated user services for the core Focus mode.

## v4.1.0 — Focus integrations and polish

- Add optional Focus controls through CornerNote's existing local IPC: status,
  start, pause or resume, skip, and reset. Keep `corner-note toggle` working as
  it does today.
- Add opt-in keep-awake behavior through a platform backend where supported,
  and clearly show when the request is unavailable.
- Refine task import, date navigation, completion notifications, and the
  compact timer indicator based on use across the supported desktop matrix.

## Compatibility principles

- Treat the compatibility matrix as a list of tested combinations, not a claim
  that a toolkit works identically on every desktop or window manager.
- Keep the core timer, task list, and note state independent of desktop-only
  capabilities.
- Preserve existing settings and note data during migrations, and keep optional
  integrations disabled until the user enables them.

# Contributing

On Linux, run CornerNote from a checkout in an X11 or Wayland session after
installing the dependencies listed in the README. GNOME uses a normal window;
gtk-layer-shell is optional and used only for other Wayland overlays:

```sh
python3 src/main.py
```

In another terminal, use `./corner-note show` to open the running window.
On Windows, use the generated MSYS2 UCRT64 launchers from the README setup so
the DLL and typelib environment is available.

The Windows setup executable is defined in
`packaging/windows/CornerNote.iss`. Its post-install step invokes the same
PowerShell implementation as the repository-root helper, so changes to
launcher generation or startup behavior belong in
`packaging/windows/install.ps1`. Build it with Inno Setup 6 from the
repository root:

```powershell
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" packaging\windows\CornerNote.iss
```

The output is `dist\windows\CornerNote-Setup.exe`. Windows CI compiles that
same script, calculates its SHA-256 digest, and uploads both files as the
`CornerNote-Windows-Installer` artifact. Compiling does not require MSYS2;
running the resulting setup currently requires the UCRT64 runtime described in
the README. The executable does not bundle Python/GTK. `/MSYS2ROOT=...` and
`/AUTOSTART=keep|enable|disable` provide explicit runtime and startup choices
for unattended setup.

The Linux repository-root scripts delegate to `packaging/linux/`. Keep package
manager calls and desktop/session detection there; do not use sudo for the
user configuration or startup portion of the installer. `--gnome-extension`
is an explicit optional Linux integration and must remain per-user.

After compilation, Windows CI sets `CORNERNOTE_WINDOWS_INSTALL_TESTS=1` and
`CORNERNOTE_WINDOWS_SETUP` to run `tests/test_windows_native_install.py`. It
exercises the real PowerShell installer and setup executable, generated
shortcuts and command wrappers, a GTK Win32 daemon, reinstallation, startup
changes, and uninstall. Paths include spaces, Unicode, and command
metacharacters. The test restores Start-menu/Startup shortcuts afterward but
the setup variant registers a real uninstall entry: **run it only on a
disposable Windows test account**. These checks are defined in source; their
native runner result and manual desktop testing remain pending.

The optional GNOME Shell popup is separate from the GTK frontend. Install it
with `python3 packaging/gnome/install_extension.py`, log out and back in, then
enable `cornernote@checksmc.github.io`. It sends JSON drafts over stdin to
`corner-note shell submit`; `shell status` reports the configured destination.
Neither action starts the daemon or imports GTK. The extension installer
records the checkout/interpreter in `bridge.json`; no command shell interprets
note text. See the [GNOME quick start](README.md#gnome-quick-start).

Run the headless suite with pytest (use the UCRT64 Python on Windows):

```sh
python3 -m pytest tests/
```

The suite covers desktop selection and placement without GTK, window
integrations with fake APIs, command transports, and installer behavior in
temporary directories. It does not connect to the live daemon or modify the
installed app. User feedback confirms GNOME behavior and Fedora Wayland
Sway/Niri sessions. The reported Windows CI failures have source fixes;
native CI rerun and manual testing remain pending.

With Node.js installed, pytest also runs `tests/test_gnome_extension.mjs`,
loading the real extension with isolated Shell/Gio substitutes. The checks
cover hide and disable/enable draft retention, asynchronous save success and
failure, duplicate submission, keyboard actions, and stale status replies.
They do not render native Shell widgets. Without Node.js this one check skips;
Python bridge and temporary-directory extension installation tests still run.
The direct JavaScript command is:

```sh
node --experimental-vm-modules tests/test_gnome_extension.mjs
```

GNOME's [extension testing guide](https://gjs.guide/extensions/development/creating.html#testing-the-extension)
describes nested sessions for native testing. After changing extension code,
reinstall it and start a fresh Shell session because modules are cached.

GTK integration tests are optional and use a separate test display. They need
GTK 3, PyGObject, and Cairo, but do not need gtk-layer-shell. Start GTK's
Broadway backend in one terminal:

```sh
broadwayd --address=127.0.0.1 --port=8085 :5
```

Then run the GTK tests from another terminal:

```sh
GDK_BACKEND=broadway BROADWAY_DISPLAY=:5 CORNERNOTE_GTK_TESTS=1 python3 -m pytest tests/test_gtk_ui.py tests/test_update_gtk.py
```

Alternatively, run them on a virtual X server (as CI does):

```sh
CORNERNOTE_GTK_TESTS=1 xvfb-run -a python3 -m pytest tests/test_gtk_ui.py tests/test_update_gtk.py
```

These tests inject a fake layer-shell API and exercise real GTK sizing,
formatting, settings, backend visibility, and draft interactions. Broadway and
Xvfb do not verify real compositor protocols, focus policy, panel stacking, or
all-workspace behavior.

When verifying a new desktop or WM, record its version, display backend,
monitor layout, and any required rules. Check hover and shortcut focus, open
and collapsed stacking, monitor selection, suspend/resume, and draft
preservation. For a normal window, check show/hide, Quit, and preserved
disabled preferences instead of overlay features. Update the README matrix
only with what was actually tested; keep unverified targets marked as such.

Keep `config.example.json` identical to `DEFAULTS` in `src/config.py`; a test
enforces this. Do not commit large media: keep README images small (the demo
GIF is about 480 px wide) because every clone downloads them.

The source modules are:

- `src/main.py` — GTK interface and application assembly.
- `src/runtime.py`, `src/launcher.py` — host service selection and start/show launch.
- `src/autostart.py`, `src/autostart_view.py` — login integration status/changes
  and the independent **Apply startup** settings action.
- `src/desktop.py` — GTK layer-shell, X11, and normal-window integrations.
- `src/desktop_contract.py` — `DesktopBackend`, `BackendFactory`, and capability data.
- `src/desktop_policy.py` — display capability selection and placement geometry.
- `src/session_policy.py` — GNOME identification for managed-window behavior.
- `src/host_contract.py`, `src/linux_glib.py` — lifecycle interfaces and Linux adapters.
- `src/state.py` — active tab, independent drafts, and editing transitions.
- `src/draft_store.py` — local recovery snapshots and format validation.
- `src/draft_tabs.py` — GTK tab controls and per-tab selection and preview.
- `src/note_service.py` — shared draft submission through the existing note writers.
- `src/obsidian.py` — Markdown path selection and append writer.
- `src/config.py`, `src/paths.py` — configuration persistence and injected path policy.
- `src/palette.py`, `src/style.py` — palette data/readers and GTK CSS rendering.
- `src/ipc_protocol.py`, `src/ipc.py`, `src/ipc_glib.py` — command protocol,
  Unix transport/client, and GLib watch adapter.
- `src/windows_ipc.py`, `src/windows_glib.py` — authenticated loopback transport,
  GTK-thread command dispatch, and Windows lifecycle adapters.
- `src/settings_view.py` — settings controls, monitor choices, and vault folder picker.
- `src/style_editor.py` — appearance editor and live preview.
- `src/history.py`, `src/history_view.py` — saved-note discovery and browser.
- `src/windows_files.py` — native Windows handle checks for History reads.
- `src/markdown_render.py`, `src/markdown_view.py` — Markdown rendering.
- `src/updater.py`, `src/update_view.py` — Git updates and their controls.

To contribute, fork the repository, create a branch, make and test your
changes, and open a pull request against `main`. Describe the change and how
you tested it; include screenshots for visible interface changes when useful.

## Architecture and new hosts

Keep dependencies directed toward the shared core and interfaces. Drafts,
submission, Markdown, configuration, and command dispatch must not import a
frontend or native window API. Frontends call that core and depend on
`DesktopBackend` and lifecycle contracts; host adapters implement those
contracts using native APIs. `main.py` assembles the GTK frontend and
`runtime.py` selects Linux or Windows host services. The desktop adapter
chooses a normal window for GNOME and Win32, with capability-based overlays
on other Linux displays. Pure display capability selection has no desktop
environment lookup.

`note_service.submit(config, state)` writes only the active draft. On success
the next tab becomes active, or the last tab resets to a blank note. Keep
recovery snapshots separate from this writer. Test recovery with an isolated
`XDG_STATE_HOME` on Linux or `LOCALAPPDATA` on Windows and a temporary vault.
Check that cancelling a discard, losing access to a folder, and failing to
submit preserve all fields. Verify a restart restores the selected tab and
that only explicit submission changes Markdown files.

Config loading accepts
`load_config(path, paths=provider)`; the explicit path wins, and `PathProvider`
supplies expansion and a default location. `LinuxPaths` preserves XDG defaults;
`WindowsPaths` uses the Windows user profile and application-data locations.
When reusing the GTK frontend, pass that chosen file to
`CornerNote(config, config_path=path)` so settings save to the same destination.
`style.py` keeps older exports for compatibility; new core imports should use
`config.py` or `palette.py` directly.

To add a frontend or host:

1. Implement `DesktopBackend` and provide a `BackendFactory` for its native
   window objects. Report actual capabilities and handle focus through
   `focus_on_expand()`; keep desktop-name branching out of the frontend.
2. Supply a `PathProvider` when the host needs different path conventions.
   Retain configuration migrations and reuse `note_service` and the existing
   note/history protections.
3. Reuse command dispatch from `ipc_protocol.py` and provide a `CommandServer`
   transport for the host. `ipc_glib.start_server()` accepts a transport
   factory for GLib-compatible transports; another event loop needs its own
   adapter. Preserve `toggle` and idempotent `show`; `launch` belongs to the
   client and starts a daemon only when needed before sending `show`.
4. Supply lifecycle subscriptions with idempotent `close()` cleanup. Sleep
   monitors deliver plain booleans through `SleepMonitorFactory`; Unix
   signals and logind details belong in the Linux adapter. Clean up callbacks
   before releasing their resources.
5. Assemble the adapters in a host entry point, define its support policy,
   packaging, startup, and shortcuts, then verify real desktop behavior before
   updating the compatibility matrix.

The shipped GNOME normal-window and experimental Windows adapters now use
these interfaces. Windows dispatches authenticated loopback commands back to
the GTK thread; its sleep subscription currently emits no power events.
Managed windows do not need layer-surface recovery. The Qt frontend remains
planned work.

Startup changes apply the installed integration first and persist the
`autostart` boolean only after success. `null` retains installer defaults:
Linux startup on; Windows retains an existing Startup shortcut or stays opt-in.
Test that service/XDG/Windows Startup changes never start, stop, or restart
the daemon and that reinstalling respects saved choices. The control does not
edit manually configured WM startup commands.

## Manual desktop checks

The user confirmed GNOME behaves as expected, without specifying its session
type or version. Sway and Niri were confirmed on Fedora Wayland with the same
existing installation. Windows still awaits a manual test; native CI has
failed and fixes are in progress. Use these checklists for detailed follow-up
and regression checks, recording versions, the reported backend, output layout,
and custom rules rather than assuming every item was covered by user feedback.

### GNOME

- Install and enable the top-bar extension on a recorded Shell version
  (45–51 are implementation targets). Click its note icon; check popup
  placement, keyboard focus, multiline Enter, copy/paste, scrolling with a long
  note, Ctrl+Enter save, and Escape/outside-click hide.
- Use a temporary vault. Save Markdown and Unicode, append with a `.md` title,
  and check dates including `none`. Make the vault unavailable and verify the
  draft survives a failed write. Click Save twice and check for one entry.
- Hide/reopen, lock/unlock, and disable/re-enable with a draft. It should
  remain available within the same Shell process. Save before logout/restart;
  popup draft recovery across Shell restarts is not implemented. Verify the
  full-editor action opens the app without replacing the popup draft.
- Install, open CornerNote from the app menu with the daemon stopped, and
  launch it again while visible. Confirm both launches show the same draft.
- Set the `corner-note launch` custom shortcut described in the README. Check
  focus from another app, titlebar close/hide, reopening, and draft retention
  on Wayland and X11. Verify overlay-only settings stay disabled and retain
  their values.
- Save to a temporary test vault; check History, appearance, and suspend/resume.
  Confirm **Quit** cancels safely with a draft or exits after confirmation.

### Windows

- Install against MSYS2 UCRT64, including paths with spaces. Verify the
  Start-menu shortcut starts and shows the note without a console window.
- Reopen, toggle, close/hide, and Quit with a draft; confirm cancellation keeps
  the text. Test saving to a temporary vault, History, appearance, and the
  `%APPDATA%` config and `%LOCALAPPDATA%` endpoint/log locations.
- Check optional Startup, sleep/resume, duplicate launch handling, and local
  command authentication. Run the uninstaller after quitting and confirm
  default settings remain unless `-PurgeConfig` is selected.
- Check **Start at login → Apply startup**, all three `autostart` CLI actions,
  `-Autostart`/`-NoAutostart`, and preference retention on reinstallation.

### Sway and Niri

The same existing installation worked in both Fedora Wayland sessions.
Further compositor checks should record the active backend and cover:

- Start the daemon in the selected session and run `corner-note toggle`. Confirm
  it reports `layer-shell`, opens with keyboard focus, and toggles closed.
- Hover the collapsed tab, type a draft, move away, and reopen. Confirm the
  draft survives and the open/closed stacking choices behave as requested.
- Change output, edge, offsets, and dimensions; check the visible tab on each
  output and after connecting or disconnecting one.
- Suspend and resume, then reopen the draft. Check settings, History, and a
  save to a temporary test vault. Record any focus, panel, or surface failures
  alongside the existing user-confirmed result in the matrix.
- Toggle **Start at login** using **Apply startup**, then reinstall with and
  without `--no-autostart`/`--autostart`. Confirm future-login entries follow
  the saved choice while the running daemon and draft remain intact. Any
  manually added WM startup command must be managed separately.

# Contributing

Run CornerNote from a checkout in a non-GNOME X11 or Wayland session after
installing the dependencies listed in the README. gtk-layer-shell is optional
and used only for Wayland overlays:

```sh
python3 src/main.py
```

Run the headless suite with pytest:

```sh
python3 -m pytest tests/
```

The suite covers session policy and placement without GTK, window integrations
with fake APIs, and installer behavior in temporary directories. It does not
connect to the live daemon or modify the installed app.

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
preservation. For a normal Wayland window, check show/hide and preserved
disabled preferences instead of overlay features. Update the README matrix
only with what was actually tested; keep unverified targets marked as such.

Keep `config.example.json` identical to `DEFAULTS` in `src/config.py`; a test
enforces this. Do not commit large media: keep README images small (the demo
GIF is about 480 px wide) because every clone downloads them.

The source modules are:

- `src/main.py` — GTK interface and Linux application assembly.
- `src/desktop.py` — GTK layer-shell, X11, and normal-window integrations.
- `src/desktop_contract.py` — `DesktopBackend`, `BackendFactory`, and capability data.
- `src/desktop_policy.py` — display capability selection and placement geometry.
- `src/session_policy.py` — current Linux support policy, including the GNOME restriction.
- `src/host_contract.py`, `src/linux_glib.py` — lifecycle interfaces and Linux adapters.
- `src/state.py` — draft buffer and note interaction state machine.
- `src/note_service.py` — shared draft submission through the existing note writers.
- `src/obsidian.py` — Markdown path selection and append writer.
- `src/config.py`, `src/paths.py` — configuration persistence and injected path policy.
- `src/palette.py`, `src/style.py` — palette data/readers and GTK CSS rendering.
- `src/ipc_protocol.py`, `src/ipc.py`, `src/ipc_glib.py` — command protocol,
  Unix transport/client, and GLib watch adapter.
- `src/settings_view.py` — settings controls, monitor choices, and vault folder picker.
- `src/style_editor.py` — appearance editor and live preview.
- `src/history.py`, `src/history_view.py` — saved-note discovery and browser.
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
contracts using native APIs. `main.py` currently assembles the GTK frontend
with Linux adapters and applies the Linux session policy. Desktop capability
selection itself has no GNOME restriction or environment lookup.

`note_service.submit(config, state)` writes the current draft and resets state
only after success. Frontends copy their controls into state before calling
it, then refresh the controls after success. Config loading accepts
`load_config(path, paths=provider)`; the explicit path wins, and `PathProvider`
supplies expansion and a default location. Linux defaults remain unchanged.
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
   adapter. Keep `corner-note toggle` behavior consistent.
4. Supply lifecycle subscriptions with idempotent `close()` cleanup. Sleep
   monitors deliver plain booleans through `SleepMonitorFactory`; Unix
   signals and logind details belong in the Linux adapter. Clean up callbacks
   before releasing their resources.
5. Assemble the adapters in a host entry point, define its support policy,
   packaging, startup, and shortcuts, then verify real desktop behavior before
   updating the compatibility matrix.

These interfaces allow future GNOME or Windows integrations to be developed
separately. They do not provide those integrations today: the current entry
point and installer still target non-GNOME Linux, and only `LinuxPaths` ships.
The Qt frontend also remains planned work.

## Manual Sway check

Sway testing is pending; automated GTK tests do not replace this session test.
Record the Sway version, backend reported at startup, output layout, and any
custom rules, then check:

- Start the daemon in the Sway session and run `corner-note toggle`. Confirm
  it reports `layer-shell`, opens with keyboard focus, and toggles closed.
- Hover the collapsed tab, type a draft, move away, and reopen. Confirm the
  draft survives and the open/closed stacking choices behave as requested.
- Change output, edge, offsets, and dimensions; check the visible tab on each
  output and after connecting or disconnecting one.
- Suspend and resume, then reopen the draft. Check settings, History, and a
  save to a temporary test vault. Record any focus, panel, or surface failures
  before marking Sway verified in the matrix.

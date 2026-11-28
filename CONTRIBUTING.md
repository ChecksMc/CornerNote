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

Keep `config.example.json` identical to `DEFAULTS` in `src/style.py`; a test
enforces this. Do not commit large media: keep README images small (the demo
GIF is about 480 px wide) because every clone downloads them.

The source modules are:

- `src/main.py` — GTK interface and daemon entry point.
- `src/desktop.py` — GTK layer-shell, X11, and normal-window integrations.
- `src/desktop_policy.py` — toolkit-independent policy, capabilities, and
  placement; keep it free of GTK imports for reuse by the Qt port.
- `src/state.py` — draft buffer and note interaction state machine.
- `src/obsidian.py` — Markdown path selection and append writer.
- `src/ipc.py` — GLib-integrated Unix socket server and client.
- `src/style.py` — configuration, palette loading, and GTK CSS.
- `src/settings_view.py` — settings controls, monitor choices, and vault folder picker.
- `src/style_editor.py` — appearance editor and live preview.
- `src/history.py`, `src/history_view.py` — saved-note discovery and browser.
- `src/markdown_render.py`, `src/markdown_view.py` — Markdown rendering.
- `src/updater.py`, `src/update_view.py` — Git updates and their controls.

To contribute, fork the repository, create a branch, make and test your
changes, and open a pull request against `main`. Describe the change and how
you tested it; include screenshots for visible interface changes when useful.

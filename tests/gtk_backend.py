"""A fake layer-shell API for GTK tests on isolated X11/Broadway displays."""

from types import SimpleNamespace


def fake_layer_shell():
    margins = {}

    def ignore(*_args):
        pass

    return SimpleNamespace(
        Edge=SimpleNamespace(TOP=0, BOTTOM=1, LEFT=2, RIGHT=3),
        Layer=SimpleNamespace(BOTTOM=1, OVERLAY=3),
        init_for_window=ignore,
        set_namespace=ignore,
        set_layer=ignore,
        set_monitor=ignore,
        set_anchor=ignore,
        set_margin=lambda _window, edge, value: margins.__setitem__(edge, value),
        get_margin=lambda _window, edge: margins.get(edge, 0),
        set_exclusive_zone=ignore,
        set_keyboard_interactivity=ignore,
    )

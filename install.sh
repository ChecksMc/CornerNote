#!/usr/bin/env bash
set -euo pipefail

AUTOSTART_OVERRIDE=""
if [[ $# == 1 && "${1}" == --autostart ]]; then
  AUTOSTART_OVERRIDE=true
elif [[ $# == 1 && "${1}" == --no-autostart ]]; then
  AUTOSTART_OVERRIDE=false
elif [[ $# != 0 ]]; then
  echo "Usage: $0 [--autostart | --no-autostart]" >&2
  exit 2
fi

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
CONFIG_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/cornernote"
APP_DIR="${XDG_DATA_HOME:-${HOME}/.local/share}/applications"
UNIT_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/systemd/user"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/autostart"

echo "CornerNote source: ${PROJECT_DIR}"
# Budgie historically advertises Budgie:GNOME for application integration, but
# runs its own desktop. See BuddiesOfBudgie/budgie-desktop issue 747.
session_is_gnome() {
  local desktop_value desktop_name
  local current_desktop="${1-${XDG_CURRENT_DESKTOP:-}}"
  local session_desktop="${2-${XDG_SESSION_DESKTOP:-}}"
  local desktop_session="${3-${DESKTOP_SESSION:-}}"
  local -a desktop_names
  desktop_value="${current_desktop}"
  desktop_value="${desktop_value,,}"
  desktop_value="${desktop_value//:/ }"
  desktop_value="${desktop_value//;/ }"
  desktop_value="${desktop_value//$'\n'/ }"
  read -r -a desktop_names <<< "${desktop_value}"
  for desktop_name in "${desktop_names[@]}"; do
    case "${desktop_name}" in budgie|x-budgie) return 1 ;; esac
  done
  # Desktop names are identifiers, not arbitrary substrings: ubuntu:GNOME and
  # gnome-classic are GNOME; Cinnamon is a separate desktop.
  for desktop_value in "${current_desktop}" "${session_desktop}" "${desktop_session}"; do
    desktop_value="${desktop_value,,}"
    desktop_value="${desktop_value//:/ }"
    desktop_value="${desktop_value//;/ }"
    desktop_value="${desktop_value//$'\n'/ }"
    read -r -a desktop_names <<< "${desktop_value}"
    for desktop_name in "${desktop_names[@]}"; do
      case "${desktop_name}" in gnome|gnome-*) return 0 ;; esac
    done
  done
  return 1
}
GNOME_SESSION=0
if session_is_gnome; then
  GNOME_SESSION=1
  echo "GNOME uses a normal CornerNote window; toggle or close it to hide and keep your draft."
fi

SESSION_TYPE="${XDG_SESSION_TYPE:-}"
if [[ -z "${SESSION_TYPE}" ]]; then
  if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
    SESSION_TYPE=wayland
  elif [[ -n "${DISPLAY:-}" ]]; then
    SESSION_TYPE=x11
  fi
fi
if [[ "${SESSION_TYPE}" != wayland && "${SESSION_TYPE}" != x11 ]]; then
  echo "Run the installer from an X11 or Wayland graphical session." >&2
  exit 1
fi

dependencies_available() {
  command -v python3 >/dev/null 2>&1 && python3 -c 'import gi; import cairo; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk' >/dev/null 2>&1
}

layer_shell_available() {
  python3 -c 'import gi; gi.require_version("GtkLayerShell", "0.1"); from gi.repository import GtkLayerShell' >/dev/null 2>&1
}

install_packages() {
  if ((EUID == 0)); then
    "$@"
  elif command -v sudo >/dev/null 2>&1; then
    sudo "$@"
  else
    echo "Installing system packages requires root or sudo." >&2
    return 1
  fi
}

if ! dependencies_available; then
  echo "Installing GTK 3, PyGObject, and Cairo dependencies."
  if command -v apt-get >/dev/null 2>&1; then
    install_packages apt-get install -y python3 python3-gi python3-cairo gir1.2-gtk-3.0
  elif command -v rpm-ostree >/dev/null 2>&1; then
    install_packages rpm-ostree install python3 python3-gobject python3-cairo gtk3
    echo "System packages are layered. Reboot, then run install.sh again." >&2
    exit 0
  elif command -v dnf >/dev/null 2>&1; then
    install_packages dnf install -y python3 python3-gobject python3-cairo gtk3
  elif command -v pacman >/dev/null 2>&1; then
    install_packages pacman --needed --noconfirm -S python python-gobject python-cairo gtk3
  elif command -v zypper >/dev/null 2>&1; then
    install_packages zypper --non-interactive install \
      python3 python3-gobject python3-gobject-Gdk python3-cairo \
      libgtk-3-0 typelib-1_0-Gtk-3_0
  else
    echo "Could not identify a supported package manager." >&2
    echo "Install Python 3, PyGObject, GTK 3, and Cairo manually, then rerun install.sh." >&2
    exit 1
  fi
fi

if ! dependencies_available; then
  echo "Required Python, GTK, PyGObject, or Cairo modules are still unavailable." >&2
  echo "Check your distribution's package names and repositories, then rerun install.sh." >&2
  exit 1
fi

install_layer_shell() {
  if command -v apt-get >/dev/null 2>&1; then
    install_packages apt-get install -y gir1.2-gtklayershell-0.1
  elif command -v rpm-ostree >/dev/null 2>&1; then
    install_packages rpm-ostree install gtk-layer-shell
  elif command -v dnf >/dev/null 2>&1; then
    install_packages dnf install -y gtk-layer-shell
  elif command -v pacman >/dev/null 2>&1; then
    install_packages pacman --needed --noconfirm -S gtk-layer-shell
  elif command -v zypper >/dev/null 2>&1; then
    install_packages zypper --non-interactive install libgtk-layer-shell0 typelib-1_0-GtkLayerShell-0_1
  else
    return 1
  fi
}

if [[ "${SESSION_TYPE}" == wayland && "${GNOME_SESSION}" == 0 ]] && ! layer_shell_available; then
  echo "Installing optional gtk-layer-shell support for Wayland overlays."
  if ! install_layer_shell; then
    echo "Optional gtk-layer-shell installation unavailable; continuing with the normal-window fallback." >&2
  fi
  if ! layer_shell_available; then
    echo "Without gtk-layer-shell and compositor support, CornerNote uses a normal window." >&2
    echo "On rpm-ostree systems, reboot to activate newly layered packages." >&2
  fi
fi

START_AT_LOGIN="$(python3 - "${CONFIG_DIR}/config.json" "${AUTOSTART_OVERRIDE}" <<'PY'
import json
from pathlib import Path
import sys

path = Path(sys.argv[1])
try:
    settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError("configuration root must be an object")
except (OSError, ValueError) as exc:
    raise SystemExit(f"Cannot read startup preference from {path}: {exc}")
requested = sys.argv[2]
saved = settings.get("autostart")
enabled = requested == "true" if requested else (saved if isinstance(saved, bool) else True)
print("1" if enabled else "0")
PY
)"

mkdir -p "${BIN_DIR}" "${CONFIG_DIR}" "${APP_DIR}"
if [[ ! -e "${CONFIG_DIR}/config.json" ]]; then
  install -m 0644 "${PROJECT_DIR}/config.example.json" "${CONFIG_DIR}/config.json"
fi
# Only restore missing execute bits (e.g. after extracting a ZIP). Changing
# modes Git already tracks would make the built-in updater see local changes.
for executable in corner-note install.sh uninstall.sh src/main.py; do
  [[ -x "${PROJECT_DIR}/${executable}" ]] || chmod 0755 "${PROJECT_DIR}/${executable}"
done
ln -sfn "${PROJECT_DIR}/corner-note" "${BIN_DIR}/corner-note"
printf -v MAIN_SCRIPT '%q' "${PROJECT_DIR}/src/main.py"
cat > "${BIN_DIR}/cornernote-daemon" <<EOF
#!/usr/bin/env bash
export CORNERNOTE_CONFIG="\${XDG_CONFIG_HOME:-\${HOME}/.config}/cornernote/config.json"
exec /usr/bin/env python3 ${MAIN_SCRIPT}
EOF
chmod 0755 "${BIN_DIR}/cornernote-daemon"

# Quote the launcher so desktop entries work when the path contains spaces.
while IFS= read -r line; do
  if [[ "${line}" == Exec=* ]]; then
    printf 'Exec="%s" launch\n' "${BIN_DIR}/corner-note"
  else
    printf '%s\n' "${line}"
  fi
done < "${PROJECT_DIR}/cornernote.desktop" > "${APP_DIR}/cornernote.desktop"
# A running user manager alone does not mean the WM activates the graphical
# target or imports its display. Standalone WMs often do neither. Use the
# service only when it can inherit this session's display; otherwise use XDG
# autostart and provide an explicit WM-startup command below.
systemd_session_available() {
  local manager_environment display_entry
  local manager_current="" manager_session="" manager_desktop="" environment_entry
  command -v systemctl >/dev/null 2>&1 || return 1
  manager_environment="$(systemctl --user show-environment 2>/dev/null)" || return 1
  systemctl --user is-active --quiet graphical-session.target || return 1
  if [[ "${SESSION_TYPE}" == wayland ]]; then
    [[ -n "${WAYLAND_DISPLAY:-}" ]] || return 1
    display_entry="WAYLAND_DISPLAY=${WAYLAND_DISPLAY}"
  else
    [[ -n "${DISPLAY:-}" ]] || return 1
    display_entry="DISPLAY=${DISPLAY}"
  fi
  [[ $'\n'"${manager_environment}"$'\n' == *$'\n'"${display_entry}"$'\n'* ]] || return 1
  # X11 display access may depend on a session-specific cookie file. A manager
  # with the right DISPLAY but missing/different XAUTHORITY cannot open it.
  if [[ "${SESSION_TYPE}" == x11 && -n "${XAUTHORITY:-}" ]]; then
    [[ $'\n'"${manager_environment}"$'\n' == *$'\n'"XAUTHORITY=${XAUTHORITY}"$'\n'* ]] || return 1
  fi
  # GNOME selects a managed window on X11 too. If the user manager lost its
  # desktop identifiers, autostart must inherit them directly from the session.
  if [[ "${GNOME_SESSION}" == 1 ]]; then
    while IFS= read -r environment_entry; do
      case "${environment_entry}" in
        XDG_CURRENT_DESKTOP=*) manager_current="${environment_entry#*=}" ;;
        XDG_SESSION_DESKTOP=*) manager_session="${environment_entry#*=}" ;;
        DESKTOP_SESSION=*) manager_desktop="${environment_entry#*=}" ;;
      esac
    done <<< "${manager_environment}"
    session_is_gnome "${manager_current}" "${manager_session}" "${manager_desktop}" || return 1
  fi
  return 0
}

if systemd_session_available; then
  mkdir -p "${UNIT_DIR}"
  cat > "${UNIT_DIR}/cornernote.service" <<EOF
[Unit]
Description=CornerNote quick-note overlay
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart="${BIN_DIR}/cornernote-daemon"
Restart=on-failure
RestartSec=2
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=graphical-session.target
EOF
  rm -f "${AUTOSTART_DIR}/cornernote-daemon.desktop"
  systemctl --user daemon-reload
  if [[ "${START_AT_LOGIN}" == 1 ]]; then
    systemctl --user enable cornernote.service
  else
    systemctl --user disable cornernote.service
    rm -f "${UNIT_DIR}/graphical-session.target.wants/cornernote.service"
  fi
  if [[ "${START_AT_LOGIN}" == 0 ]]; then
    START_INSTRUCTIONS="${BIN_DIR}/corner-note launch (login startup is disabled)"
  elif systemctl --user is-active --quiet cornernote.service; then
    # Never restart automatically: that would discard an unsaved draft.
    START_INSTRUCTIONS="systemctl --user restart cornernote  (save any open draft first)"
  else
    START_INSTRUCTIONS="systemctl --user start cornernote"
  fi
else
  # Disable a previous service installation for future logins without stopping
  # any running daemon (and its unsaved draft) in the current session.
  if [[ -f "${UNIT_DIR}/cornernote.service" ]]; then
    if command -v systemctl >/dev/null 2>&1; then
      systemctl --user disable cornernote.service >/dev/null 2>&1 || true
    fi
    rm -f "${UNIT_DIR}/graphical-session.target.wants/cornernote.service"
  fi
  if [[ "${START_AT_LOGIN}" == 1 ]]; then
    mkdir -p "${AUTOSTART_DIR}"
    cat > "${AUTOSTART_DIR}/cornernote-daemon.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=CornerNote daemon
Comment=Start the CornerNote quick-note overlay at login
Exec="${BIN_DIR}/cornernote-daemon"
Terminal=false
NoDisplay=true
X-KDE-StartupNotify=false
EOF
    START_INSTRUCTIONS="Log out and back in, or run ${BIN_DIR}/cornernote-daemon"
  else
    rm -f "${AUTOSTART_DIR}/cornernote-daemon.desktop"
    START_INSTRUCTIONS="${BIN_DIR}/corner-note launch (login startup is disabled)"
  fi
fi

# Commit an explicit preference only after startup-entry changes succeeded.
if [[ -n "${AUTOSTART_OVERRIDE}" ]]; then
  python3 - "${CONFIG_DIR}/config.json" "${AUTOSTART_OVERRIDE}" <<'PY'
import json
import os
from pathlib import Path
import sys
import tempfile

path = Path(sys.argv[1])
settings = json.loads(path.read_text(encoding="utf-8"))
if not isinstance(settings, dict):
    raise SystemExit("Configuration root must be an object")
settings["autostart"] = sys.argv[2] == "true"
fd, temporary = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=path.parent)
try:
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(settings, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
except BaseException:
    try:
        os.unlink(temporary)
    except OSError:
        pass
    raise
PY
fi

echo
echo "Installed. Start it with: ${START_INSTRUCTIONS}"
echo "Bind a global shortcut using your desktop settings or window-manager configuration."
echo "Shortcut command: ${BIN_DIR}/corner-note launch"
if [[ "${START_AT_LOGIN}" == 1 ]]; then
  echo "If your WM does not process XDG autostart, add ${BIN_DIR}/cornernote-daemon to its startup configuration."
fi
if [[ "${GNOME_SESSION}" == 1 ]]; then
  echo "To add the experimental GNOME top-bar quick-note popup, run:"
  printf '  python3 %q\n' "${PROJECT_DIR}/packaging/gnome/install_extension.py"
fi
echo "Uninstall with: ${PROJECT_DIR}/uninstall.sh"

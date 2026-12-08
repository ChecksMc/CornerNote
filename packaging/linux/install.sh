#!/usr/bin/env bash
set -euo pipefail

# The repository-root install.sh is a stable entry point. Keep the actual
# implementation here so source archives and package builders can reuse it.

AUTOSTART_OVERRIDE=""
INSTALL_GNOME_EXTENSION=0

usage() {
  cat <<'EOF'
Usage: install.sh [options]

Install CornerNote for the current user. System packages are installed only
when required; the package-manager command is printed before sudo is called.

Options:
  --autostart             Enable login startup and save that preference.
  --no-autostart          Disable login startup and save that preference.
  --gnome-extension       Install the optional GNOME Shell extension.
  --no-gnome-extension    Skip optional GNOME Shell extension installation.
  -h, --help              Show this help.
EOF
}

while (($#)); do
  case "$1" in
    --autostart)
      [[ -z "${AUTOSTART_OVERRIDE}" ]] || { echo "Choose only one startup option." >&2; usage >&2; exit 2; }
      AUTOSTART_OVERRIDE=true ;;
    --no-autostart)
      [[ -z "${AUTOSTART_OVERRIDE}" ]] || { echo "Choose only one startup option." >&2; usage >&2; exit 2; }
      AUTOSTART_OVERRIDE=false ;;
    --gnome-extension)
      [[ "${INSTALL_GNOME_EXTENSION}" == 0 ]] || { echo "Choose only one GNOME extension option." >&2; exit 2; }
      INSTALL_GNOME_EXTENSION=1 ;;
    --no-gnome-extension)
      [[ "${INSTALL_GNOME_EXTENSION}" == 0 ]] || { echo "Choose only one GNOME extension option." >&2; exit 2; }
      INSTALL_GNOME_EXTENSION=-1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
BIN_DIR="${HOME}/.local/bin"
CONFIG_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/cornernote"
APP_DIR="${XDG_DATA_HOME:-${HOME}/.local/share}/applications"
UNIT_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/systemd/user"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/autostart"

STEP=0
TOTAL_STEPS=7
step() { STEP=$((STEP + 1)); printf '\n[%d/%d] %s\n' "${STEP}" "${TOTAL_STEPS}" "$1"; }
info() { printf '  [info] %s\n' "$1"; }
required_info() { printf '  [required] %s\n' "$1"; }
optional_info() { printf '  [optional] %s\n' "$1"; }
warning() { printf '  [warning] %s\n' "$1" >&2; }
failure() { printf '  [error] %s\n' "$1" >&2; exit 1; }

if ((EUID == 0)); then
  failure "Run this installer as the desktop user, not as root. It uses sudo only for system packages so configuration and startup files remain owned by the user."
fi

# Budgie advertises Budgie:GNOME in some sessions but is not GNOME. Treating it
# as GNOME would incorrectly disable the optional layer-shell dependency.
session_is_gnome() {
  local desktop_value desktop_name
  local current_desktop="${1-${XDG_CURRENT_DESKTOP:-}}"
  local session_desktop="${2-${XDG_SESSION_DESKTOP:-}}"
  local desktop_session="${3-${DESKTOP_SESSION:-}}"
  local -a desktop_names=()

  desktop_value="${current_desktop,,}"
  desktop_value="${desktop_value//:/ }"
  desktop_value="${desktop_value//;/ }"
  desktop_value="${desktop_value//$'\n'/ }"
  read -r -a desktop_names <<< "${desktop_value}"
  for desktop_name in "${desktop_names[@]}"; do
    case "${desktop_name}" in budgie|x-budgie) return 1 ;; esac
  done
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

session_type() {
  local value="${XDG_SESSION_TYPE:-}"
  [[ -n "${value}" ]] && { printf '%s' "${value}"; return; }
  [[ -n "${WAYLAND_DISPLAY:-}" ]] && { printf 'wayland'; return; }
  [[ -n "${DISPLAY:-}" ]] && { printf 'x11'; return; }
  printf 'unknown'
}

desktop_name() {
  local value="${XDG_CURRENT_DESKTOP:-${XDG_SESSION_DESKTOP:-${DESKTOP_SESSION:-}}}"
  printf '%s' "${value:-standalone/window-manager}"
}

SESSION_TYPE="$(session_type)"
DESKTOP_NAME="$(desktop_name)"
GNOME_SESSION=0
if session_is_gnome; then GNOME_SESSION=1; fi

step "Detecting the graphical session and desktop"
if [[ "${SESSION_TYPE}" != wayland && "${SESSION_TYPE}" != x11 ]]; then
  failure "No X11 or Wayland session was detected. Run the installer from the graphical desktop where CornerNote will run."
fi
info "Session: ${SESSION_TYPE}; desktop: ${DESKTOP_NAME}"
if ((GNOME_SESSION)); then
  info "GNOME detected: CornerNote will use its normal-window backend."
  info "GNOME uses a normal CornerNote window; toggle or close it to hide and keep your draft."
else
  info "Non-GNOME desktop detected: gtk-layer-shell remains an optional Wayland integration."
fi

DISTRO_ID=unknown
DISTRO_NAME=unknown
if [[ -r /etc/os-release ]]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  DISTRO_ID="${ID:-unknown}"
  DISTRO_NAME="${PRETTY_NAME:-${DISTRO_ID}}"
fi

PACKAGE_MANAGER=""
if command -v rpm-ostree >/dev/null 2>&1; then
  PACKAGE_MANAGER=rpm-ostree
elif command -v apt-get >/dev/null 2>&1; then
  PACKAGE_MANAGER=apt-get
elif command -v dnf >/dev/null 2>&1; then
  PACKAGE_MANAGER=dnf
elif command -v pacman >/dev/null 2>&1; then
  PACKAGE_MANAGER=pacman
elif command -v zypper >/dev/null 2>&1; then
  PACKAGE_MANAGER=zypper
fi

REQUIRED_COMMAND=()
OPTIONAL_LAYER_COMMAND=()
case "${PACKAGE_MANAGER}" in
  apt-get)
    REQUIRED_COMMAND=(apt-get install -y python3 python3-gi python3-cairo gir1.2-gtk-3.0)
    OPTIONAL_LAYER_COMMAND=(apt-get install -y gir1.2-gtklayershell-0.1) ;;
  rpm-ostree)
    REQUIRED_COMMAND=(rpm-ostree install python3 python3-gobject python3-cairo gtk3)
    OPTIONAL_LAYER_COMMAND=(rpm-ostree install gtk-layer-shell) ;;
  dnf)
    REQUIRED_COMMAND=(dnf install -y python3 python3-gobject python3-cairo gtk3)
    OPTIONAL_LAYER_COMMAND=(dnf install -y gtk-layer-shell) ;;
  pacman)
    REQUIRED_COMMAND=(pacman --needed --noconfirm -S python python-gobject python-cairo gtk3)
    OPTIONAL_LAYER_COMMAND=(pacman --needed --noconfirm -S gtk-layer-shell) ;;
  zypper)
    REQUIRED_COMMAND=(zypper --non-interactive install python3 python3-gobject python3-gobject-Gdk python3-cairo libgtk-3-0 typelib-1_0-Gtk-3_0)
    OPTIONAL_LAYER_COMMAND=(zypper --non-interactive install libgtk-layer-shell0 typelib-1_0-GtkLayerShell-0_1) ;;
esac

step "Detecting ${DISTRO_NAME} and checking required dependencies"
info "Distribution ID: ${DISTRO_ID}"
info "Package manager: ${PACKAGE_MANAGER:-not found}"

dependencies_available() {
  command -v python3 >/dev/null 2>&1 &&
    python3 -c 'import gi; import cairo; gi.require_version("Gtk", "3.0"); from gi.repository import Gtk' >/dev/null 2>&1
}
layer_shell_available() {
  python3 -c 'import gi; gi.require_version("GtkLayerShell", "0.1"); from gi.repository import GtkLayerShell' >/dev/null 2>&1
}
command_text() {
  local result="" argument
  for argument in "$@"; do
    printf -v argument '%q' "${argument}"
    result+="${argument} "
  done
  printf '%s' "${result% }"
}

run_system_command() {
  local command_line
  command_line="$(command_text "$@")"
  if [[ "${CORNERNOTE_OPTIONAL_COMMAND:-0}" == 1 ]]; then
    optional_info "The package manager writes system locations such as /usr, so administrator access is required only for this optional step."
  else
    required_info "The package manager writes system locations such as /usr, so administrator access is required for this step."
  fi
  if ((EUID == 0)); then
    info "Command: ${command_line}"
    "$@"
    return
  fi
  if ! command -v sudo >/dev/null 2>&1; then
    warning "sudo is not available. Run this command manually as an administrator, then rerun the installer:"
    printf '    %s\n' "${command_line}" >&2
    return 1
  fi
  info "Command that will be run: sudo ${command_line}"
  if [[ -t 0 && -t 1 && "${CORNERNOTE_ASSUME_YES:-0}" != 1 ]]; then
    local answer
    if [[ "${CORNERNOTE_OPTIONAL_COMMAND:-0}" == 1 ]]; then
      read -r -p '  Continue with the optional system-package step? [y/N] ' answer
    else
      read -r -p '  Continue with the required system-package step? [y/N] ' answer
    fi
    [[ "${answer}" =~ ^[Yy]([Ee][Ss])?$ ]] || {
      warning "Package installation cancelled. No user configuration or startup files were changed."
      return 1
    }
  fi
  sudo "$@"
}

if dependencies_available; then
  required_info "Python 3, PyGObject, Cairo, and GTK 3 are already available."
else
  required_info "Python 3, PyGObject, Cairo, and GTK 3 are missing or incomplete."
  [[ -n "${PACKAGE_MANAGER}" ]] || failure "No supported package manager was found. Install Python 3, PyGObject, Cairo, and GTK 3 manually, then rerun install.sh."
  printf '  [required] Planned package command: %s\n' "$(command_text "${REQUIRED_COMMAND[@]}")"
  if ! run_system_command "${REQUIRED_COMMAND[@]}"; then
    failure "Required dependency installation failed. The command above can be rerun manually; no user configuration or startup files were changed."
  fi
  if [[ "${PACKAGE_MANAGER}" == rpm-ostree ]]; then
    warning "rpm-ostree layered the required packages. Reboot, then run install.sh again."
    exit 0
  fi
  dependencies_available || failure "The required GTK modules are still unavailable after package installation. Check the package-manager output and rerun install.sh."
fi

step "Checking optional desktop integrations"
if [[ "${SESSION_TYPE}" == wayland && "${GNOME_SESSION}" == 0 ]] && ! layer_shell_available; then
  optional_info "gtk-layer-shell enables the edge overlay on Wayland; the normal-window fallback works without it."
  if [[ ${#OPTIONAL_LAYER_COMMAND[@]} -eq 0 ]]; then
    warning "No supported package command is available for optional gtk-layer-shell; continuing with the normal-window fallback."
  else
    printf '  [optional] Planned package command: %s\n' "$(command_text "${OPTIONAL_LAYER_COMMAND[@]}")"
    if ! CORNERNOTE_OPTIONAL_COMMAND=1 run_system_command "${OPTIONAL_LAYER_COMMAND[@]}"; then
      warning "Optional gtk-layer-shell installation failed or was declined; continuing with the normal-window fallback."
    fi
    if ! layer_shell_available; then
      warning "gtk-layer-shell is still unavailable. CornerNote will use a normal window on this session."
      [[ "${PACKAGE_MANAGER}" == rpm-ostree ]] && warning "Reboot after rpm-ostree layering before retrying the optional integration."
    fi
  fi
else
  optional_info "No additional system package is needed for this desktop/session."
fi

step "Preparing user-owned configuration and launchers"
info "All files below are written as the current user; sudo is not used for this step."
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
while IFS= read -r line; do
  if [[ "${line}" == Exec=* ]]; then
    printf 'Exec="%s" launch\n' "${BIN_DIR}/corner-note"
  else
    printf '%s\n' "${line}"
  fi
done < "${PROJECT_DIR}/cornernote.desktop" > "${APP_DIR}/cornernote.desktop"

step "Configuring per-user login startup"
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
  if [[ "${SESSION_TYPE}" == x11 && -n "${XAUTHORITY:-}" ]]; then
    [[ $'\n'"${manager_environment}"$'\n' == *$'\n'"XAUTHORITY=${XAUTHORITY}"$'\n'* ]] || return 1
  fi
  if ((GNOME_SESSION)); then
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
    START_INSTRUCTIONS="systemctl --user restart cornernote  (save any open draft first)"
  else
    START_INSTRUCTIONS="systemctl --user start cornernote"
  fi
  info "Configured a user systemd service without stopping an existing daemon."
else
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
  info "Configured XDG autostart; standalone window managers may need a manual startup rule."
fi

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

step "Installing optional GNOME Shell integration"
if ((GNOME_SESSION)) && ((INSTALL_GNOME_EXTENSION == 1)); then
  optional_info "Installing the GNOME Shell extension into the current user's data directory."
  if ! CORNERNOTE_CONFIG="${CONFIG_DIR}/config.json" python3 "${PROJECT_DIR}/packaging/gnome/install_extension.py"; then
    failure "The optional GNOME Shell extension could not be installed. The main CornerNote installation is complete; rerun with --gnome-extension after fixing the reported error."
  fi
elif ((GNOME_SESSION)) && ((INSTALL_GNOME_EXTENSION == -1)); then
  info "Optional GNOME Shell extension installation was explicitly skipped."
elif ((GNOME_SESSION)); then
  info "Optional GNOME Shell extension was not requested."
  info "Install it later with: CORNERNOTE_CONFIG='${CONFIG_DIR}/config.json' python3 '${PROJECT_DIR}/packaging/gnome/install_extension.py'"
elif ((INSTALL_GNOME_EXTENSION == 1)); then
  warning "--gnome-extension was requested, but the current desktop is not GNOME; no extension was installed."
else
  info "GNOME Shell integration is not applicable to this desktop."
fi

step "Finishing installation"
echo
echo "CornerNote installation completed for ${DESKTOP_NAME} (${SESSION_TYPE})."
echo "Start it with: ${START_INSTRUCTIONS}"
echo "Bind a global shortcut using your desktop settings or window-manager configuration."
echo "Shortcut command: ${BIN_DIR}/corner-note launch"
if [[ "${START_AT_LOGIN}" == 1 ]]; then
  echo "If your WM does not process XDG autostart, add ${BIN_DIR}/cornernote-daemon to its startup configuration."
fi
echo "Uninstall with: ${PROJECT_DIR}/uninstall.sh"

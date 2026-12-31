"""Installer integration checks with an isolated home and stub system tools."""

from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home with spaces"
        self.home.mkdir()
        self.project = self.root / "checkout with spaces"
        self.project.mkdir()
        (self.project / "src").mkdir()
        (self.project / "packaging" / "linux").mkdir(parents=True)
        (self.project / "packaging" / "gnome").mkdir(parents=True)
        for name in ("install.sh", "uninstall.sh", "corner-note",
                     "cornernote.desktop", "config.example.json", "src/main.py"):
            shutil.copy2(ROOT / name, self.project / name)
        shutil.copy2(ROOT / "packaging/linux/install.sh",
                     self.project / "packaging/linux/install.sh")
        shutil.copy2(ROOT / "packaging/gnome/install_extension.py",
                     self.project / "packaging/gnome/install_extension.py")
        shutil.copytree(ROOT / "extensions", self.project / "extensions")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # The restricted PATH prevents a missing stub from reaching a real
        # package manager or systemctl. File utilities receive only temp paths.
        for name in ("dirname", "mkdir", "install", "chmod", "ln", "rm", "cat"):
            (self.bin / name).symlink_to(shutil.which(name))
        self.write_tool("sudo", 'exec "$@"\n')
        self.write_tool("python3", '''printf 'python %s\\n' "$*" >> "$INSTALL_LOG"
if [[ "${1:-}" == - ]]; then exec "$INSTALL_TEST_PYTHON" "$@"; fi
if [[ "${1:-}" == *install_extension.py ]]; then exec "$INSTALL_TEST_PYTHON" "$@"; fi
case "$*" in
  *GtkLayerShell*) test -f "$LAYER_READY" ;;
  *) test -f "$GTK_READY" ;;
esac
''')
        self.write_tool("apt-get", '''printf 'apt-get %s\\n' "$*" >> "$INSTALL_LOG"
case "$*" in
  *gtklayershell*)
    test "$OPTIONAL_INSTALL_FAIL" != 1 || exit 1
    : > "$LAYER_READY" ;;
  *)
    test "$CORE_INSTALL_FAIL" != 1 || exit 1
    : > "$GTK_READY" ;;
esac
''')
        self.write_tool("systemctl", '''printf 'systemctl %s\\n' "$*" >> "$INSTALL_LOG"
case "$*" in
  '--user show-environment')
    test "$MANAGER_AVAILABLE" = 1 || exit 1
    printf '%s\\n' "$MANAGER_ENVIRONMENT" ;;
  '--user is-active --quiet graphical-session.target') test "$GRAPHICAL_ACTIVE" = 1 ;;
  '--user is-active --quiet cornernote.service') test "$DAEMON_ACTIVE" = 1 ;;
  '--user enable cornernote.service') test "${ENABLE_FAIL:-0}" != 1 ;;
  *) exit 0 ;;
esac
''')
        self.env = {
            "PATH": str(self.bin), "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / "config"),
            "XDG_DATA_HOME": str(self.home / "data"),
            "XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "XFCE",
            "DISPLAY": ":9", "INSTALL_LOG": str(self.root / "commands.log"),
            "GTK_READY": str(self.root / "gtk-ready"),
            "LAYER_READY": str(self.root / "layer-ready"),
            "OPTIONAL_INSTALL_FAIL": "0", "CORE_INSTALL_FAIL": "0",
            "MANAGER_AVAILABLE": "0", "MANAGER_ENVIRONMENT": "",
            "GRAPHICAL_ACTIVE": "0", "DAEMON_ACTIVE": "0",
            "INSTALL_TEST_PYTHON": sys.executable,
        }
        Path(self.env["GTK_READY"]).touch()

    def write_tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def run_installer(self, *arguments, **updates):
        env = self.env | updates
        result = subprocess.run(["/bin/bash", str(self.project / "install.sh"), *arguments],
                                env=env, text=True, capture_output=True, timeout=10)
        self.output = result.stdout + result.stderr
        log = Path(env["INSTALL_LOG"])
        self.commands = log.read_text() if log.exists() else ""
        return result

    @property
    def autostart(self):
        return self.home / "config/autostart/cornernote-daemon.desktop"

    @property
    def service(self):
        return self.home / "config/systemd/user/cornernote.service"

    def assert_installed(self, result):
        self.assertEqual(result.returncode, 0, self.output)
        self.assertTrue((self.home / ".local/bin/cornernote-daemon").exists())
        self.assertTrue((self.home / ".local/bin/corner-note").is_symlink())
        self.assertIn('Exec="' + str(self.home),
                      (self.home / "data/applications/cornernote.desktop").read_text())
        self.assertIn('" launch\n',
                      (self.home / "data/applications/cornernote.desktop").read_text())
        for action in ("start", "restart", "stop", "disable --now"):
            self.assertNotIn("systemctl --user " + action + " ", self.commands)

    def test_x11_installs_without_layer_shell_and_keeps_existing_config(self):
        config = self.home / "config/cornernote/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"default_vault_path": "keep-this"}')
        self.assert_installed(self.run_installer())
        self.assertNotIn("GtkLayerShell", self.commands)
        self.assertNotIn("apt-get", self.commands)
        self.assertTrue(self.autostart.exists())
        self.assertEqual(config.read_text(), '{"default_vault_path": "keep-this"}')
        self.assertIn("window-manager configuration", self.output)
        self.assertIn("WM does not process XDG autostart", self.output)

    def test_no_autostart_flag_preserves_settings_and_disables_future_service_login(self):
        config = self.home / "config/cornernote/config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"default_vault_path": "keep", "unknown": {"a": 2}}))
        self.service.parent.mkdir(parents=True)
        self.service.write_text("old unit")
        wants = self.service.parent / "graphical-session.target.wants"
        wants.mkdir()
        (wants / "cornernote.service").symlink_to(self.service)
        self.autostart.parent.mkdir(parents=True)
        self.autostart.write_text("old entry")
        self.assert_installed(self.run_installer(
            "--no-autostart", MANAGER_AVAILABLE="1", MANAGER_ENVIRONMENT="DISPLAY=:9",
            GRAPHICAL_ACTIVE="1", DAEMON_ACTIVE="1"))
        self.assertTrue(self.service.exists())
        self.assertFalse(self.autostart.exists())
        self.assertFalse((wants / "cornernote.service").exists())
        self.assertIn("systemctl --user disable cornernote.service", self.commands)
        self.assertNotIn("systemctl --user enable", self.commands)
        self.assertEqual(json.loads(config.read_text()),
                         {"default_vault_path": "keep", "unknown": {"a": 2}, "autostart": False})

    def test_saved_preference_is_respected_on_reinstall(self):
        config = self.home / "config/cornernote/config.json"
        config.parent.mkdir(parents=True)
        for preference in (False, True, None):
            with self.subTest(preference=preference):
                config.write_text(json.dumps({"autostart": preference, "unknown": "keep"}))
                before = config.read_bytes()
                self.assert_installed(self.run_installer())
                self.assertEqual(self.autostart.exists(), preference is not False)
                self.assertEqual(config.read_bytes(), before)

    def test_autostart_flag_overrides_saved_false_and_persists(self):
        self.assert_installed(self.run_installer("--no-autostart"))
        self.assertFalse(self.autostart.exists())
        self.assert_installed(self.run_installer("--autostart"))
        self.assertTrue(self.autostart.exists())
        config = self.home / "config/cornernote/config.json"
        self.assertIs(json.loads(config.read_text())["autostart"], True)

    def test_autostart_preference_is_not_persisted_after_service_change_failure(self):
        config = self.home / "config/cornernote/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"autostart": false, "unknown": "keep"}')
        before = config.read_bytes()
        result = self.run_installer(
            "--autostart", MANAGER_AVAILABLE="1", MANAGER_ENVIRONMENT="DISPLAY=:9",
            GRAPHICAL_ACTIVE="1", ENABLE_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(config.read_bytes(), before)

    def test_conflicting_or_unknown_arguments_fail_before_installing(self):
        for arguments in (("--autostart", "--no-autostart"), ("--unknown",)):
            with self.subTest(arguments=arguments):
                result = self.run_installer(*arguments)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Usage:", self.output)
                self.assertFalse((self.home / ".local/bin").exists())

    def test_gnome_desktop_and_session_variants_install_without_layer_shell(self):
        for session_type in ("x11", "wayland"):
            for identifiers in ({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"},
                                {"XDG_CURRENT_DESKTOP": "GNOME-Classic:GNOME"},
                                {"XDG_SESSION_DESKTOP": "gnome-wayland"},
                                {"DESKTOP_SESSION": "gnome"}):
                with self.subTest(session_type=session_type, identifiers=identifiers):
                    Path(self.env["INSTALL_LOG"]).unlink(missing_ok=True)
                    self.assert_installed(self.run_installer(
                        XDG_SESSION_TYPE=session_type, WAYLAND_DISPLAY="wayland-1", **identifiers))
                    self.assertIn("GNOME uses a normal CornerNote window", self.output)
                    self.assertIn("keep your draft", self.output)
                    self.assertNotIn("GtkLayerShell", self.commands)
                    self.assertNotIn("apt-get", self.commands)

    @unittest.skipUnless(shutil.which("glib-compile-schemas"), "GLib schema compiler required")
    def test_gnome_extension_is_explicit_and_runs_as_the_user(self):
        (self.bin / "glib-compile-schemas").symlink_to(shutil.which("glib-compile-schemas"))
        result = self.run_installer(
            "--gnome-extension", XDG_CURRENT_DESKTOP="GNOME", XDG_SESSION_DESKTOP="GNOME"
        )
        self.assert_installed(result)
        extension = self.home / "data/gnome-shell/extensions/cornernote@checksmc.github.io"
        self.assertTrue((extension / "extension.js").exists())
        self.assertTrue((extension / "schemas/gschemas.compiled").is_file())
        bridge = json.loads((extension / "bridge.json").read_text())
        self.assertEqual(bridge["config_path"], str(self.home / "config/cornernote/config.json"))
        self.assertIn("install_extension.py", self.commands)
        self.assertNotIn("sudo", self.commands)

    def test_missing_schema_compiler_reports_optional_extension_failure(self):
        result = self.run_installer("--gnome-extension", XDG_CURRENT_DESKTOP="GNOME")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("glib-compile-schemas", self.output)
        self.assertFalse((self.home / "data/gnome-shell/extensions/cornernote@checksmc.github.io").exists())
        self.assertTrue((self.home / ".local/bin/corner-note").is_symlink())

    def test_cinnamon_and_bare_wm_x11_are_accepted(self):
        for desktop in ("X-Cinnamon", "i3", ""):
            with self.subTest(desktop=desktop):
                self.assert_installed(self.run_installer(
                    XDG_CURRENT_DESKTOP=desktop, XDG_SESSION_TYPE=""))

    def test_budgie_integration_identifier_is_not_treated_as_gnome(self):
        for desktop in ("Budgie:GNOME", "X-Budgie;GNOME"):
            with self.subTest(desktop=desktop):
                self.assert_installed(self.run_installer(
                    XDG_CURRENT_DESKTOP=desktop, XDG_SESSION_DESKTOP="gnome"))

    def test_budgie_wayland_still_installs_optional_overlay_dependency(self):
        self.assert_installed(self.run_installer(
            XDG_CURRENT_DESKTOP="Budgie:GNOME", XDG_SESSION_TYPE="wayland",
            WAYLAND_DISPLAY="wayland-1"))
        self.assertIn("apt-get install -y gir1.2-gtklayershell-0.1", self.commands)
        self.assertNotIn("GNOME uses a normal", self.output)

    def test_non_graphical_session_is_rejected(self):
        result = self.run_installer(XDG_SESSION_TYPE="tty", DISPLAY="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("graphical session", self.output)
        self.assertFalse((self.home / ".local/bin").exists())

    def test_x11_core_package_install_does_not_require_wayland_packages(self):
        Path(self.env["GTK_READY"]).unlink()
        self.assert_installed(self.run_installer())
        self.assertIn("apt-get install -y python3 python3-gi python3-cairo gir1.2-gtk-3.0", self.commands)
        self.assertNotIn("gtklayershell", self.commands)

    def test_required_package_command_is_shown_before_sudo_and_user_setup_waits(self):
        Path(self.env["GTK_READY"]).unlink()
        result = self.run_installer(CORE_INSTALL_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        planned = self.output.index("Planned package command:")
        sudo = self.output.index("Command that will be run: sudo")
        self.assertLess(planned, sudo)
        self.assertIn("administrator access is required", self.output)
        self.assertFalse((self.home / ".local/bin").exists())

    def test_missing_sudo_reports_manual_required_command_without_user_setup(self):
        (self.bin / "sudo").unlink()
        Path(self.env["GTK_READY"]).unlink()
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sudo is not available", self.output)
        self.assertIn("apt-get install -y python3 python3-gi", self.output)
        self.assertFalse((self.home / ".local/bin").exists())

    def test_other_package_managers_install_explicit_gtk3_dependencies(self):
        package_stub = (self.bin / "apt-get").read_text()
        (self.bin / "apt-get").unlink()
        for manager, expected in (
            ("dnf", "install -y python3 python3-gobject python3-cairo gtk3"),
            ("pacman", "--needed --noconfirm -S python python-gobject python-cairo gtk3"),
            ("zypper", "--non-interactive install python3 python3-gobject "
             "python3-gobject-Gdk python3-cairo libgtk-3-0 typelib-1_0-Gtk-3_0"),
        ):
            with self.subTest(manager=manager):
                package = self.bin / manager
                package.write_text(package_stub.replace("apt-get", manager))
                package.chmod(0o755)
                Path(self.env["GTK_READY"]).unlink()
                Path(self.env["INSTALL_LOG"]).unlink(missing_ok=True)
                self.assert_installed(self.run_installer())
                self.assertIn(manager + " " + expected, self.commands)
                self.assertNotIn("gtk-layer-shell", self.commands)
                package.unlink()

    def test_rpm_ostree_layers_explicit_gtk3_and_requests_reboot(self):
        package = self.bin / "rpm-ostree"
        package.write_text((self.bin / "apt-get").read_text().replace("apt-get", "rpm-ostree"))
        package.chmod(0o755)
        (self.bin / "apt-get").unlink()
        Path(self.env["GTK_READY"]).unlink()
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, self.output)
        self.assertIn("rpm-ostree install python3 python3-gobject python3-cairo gtk3", self.commands)
        self.assertIn("Reboot, then run install.sh again", self.output)
        self.assertFalse((self.home / ".local/bin").exists())

    def test_core_dependency_failure_does_not_install_launchers(self):
        Path(self.env["GTK_READY"]).unlink()
        result = self.run_installer(CORE_INSTALL_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home / ".local/bin").exists())

    def test_wayland_can_install_with_missing_optional_layer_shell(self):
        self.assert_installed(self.run_installer(
            XDG_SESSION_TYPE="wayland", WAYLAND_DISPLAY="wayland-1",
            XDG_CURRENT_DESKTOP="sway", OPTIONAL_INSTALL_FAIL="1"))
        self.assertIn("apt-get install -y gir1.2-gtklayershell-0.1", self.commands)
        self.assertIn("normal-window fallback", self.output)
        self.assertTrue(self.autostart.exists())

    def test_wayland_installs_optional_layer_shell_when_available(self):
        self.assert_installed(self.run_installer(
            XDG_SESSION_TYPE="", WAYLAND_DISPLAY="wayland-1",
            XDG_CURRENT_DESKTOP="Hyprland"))
        self.assertTrue(Path(self.env["LAYER_READY"]).exists())
        self.assertNotIn("Without gtk-layer-shell", self.output)

    def test_user_manager_without_active_graphical_target_uses_autostart(self):
        self.assert_installed(self.run_installer(
            MANAGER_AVAILABLE="1", MANAGER_ENVIRONMENT="DISPLAY=:9"))
        self.assertTrue(self.autostart.exists())
        self.assertFalse(self.service.exists())
        self.assertNotIn("systemctl --user enable", self.commands)

    def test_manager_for_another_display_uses_autostart(self):
        self.assert_installed(self.run_installer(
            MANAGER_AVAILABLE="1", MANAGER_ENVIRONMENT="DISPLAY=:0",
            GRAPHICAL_ACTIVE="1"))
        self.assertTrue(self.autostart.exists())
        self.assertFalse(self.service.exists())

    def test_matching_graphical_manager_enables_service_without_starting(self):
        self.assert_installed(self.run_installer(
            MANAGER_AVAILABLE="1", MANAGER_ENVIRONMENT="DISPLAY=:9\nOTHER=value",
            GRAPHICAL_ACTIVE="1", DAEMON_ACTIVE="1"))
        self.assertTrue(self.service.exists())
        self.assertFalse(self.autostart.exists())
        self.assertIn("systemctl --user enable cornernote.service", self.commands)
        self.assertIn("save any open draft first", self.output)
        self.assertNotIn("XDG_CURRENT_DESKTOP=", self.service.read_text())

    def test_gnome_manager_without_desktop_identifiers_uses_session_autostart(self):
        self.assert_installed(self.run_installer(
            XDG_CURRENT_DESKTOP="ubuntu:GNOME", MANAGER_AVAILABLE="1",
            MANAGER_ENVIRONMENT="DISPLAY=:9", GRAPHICAL_ACTIVE="1"))
        self.assertTrue(self.autostart.exists())
        self.assertFalse(self.service.exists())

    def test_gnome_manager_with_desktop_identifiers_enables_service(self):
        self.assert_installed(self.run_installer(
            XDG_CURRENT_DESKTOP="ubuntu:GNOME", MANAGER_AVAILABLE="1",
            MANAGER_ENVIRONMENT="DISPLAY=:9\nXDG_CURRENT_DESKTOP=ubuntu:GNOME",
            GRAPHICAL_ACTIVE="1"))
        self.assertTrue(self.service.exists())
        self.assertFalse(self.autostart.exists())

    def test_x11_service_requires_matching_session_xauthority(self):
        authority = str(self.home / ".Xauthority-session")
        for manager_environment in ("DISPLAY=:9", "DISPLAY=:9\nXAUTHORITY=/wrong/cookie"):
            with self.subTest(manager_environment=manager_environment):
                self.assert_installed(self.run_installer(
                    XAUTHORITY=authority, MANAGER_AVAILABLE="1",
                    MANAGER_ENVIRONMENT=manager_environment, GRAPHICAL_ACTIVE="1"))
                self.assertTrue(self.autostart.exists())
                self.assertFalse(self.service.exists())
        self.assert_installed(self.run_installer(
            XAUTHORITY=authority, MANAGER_AVAILABLE="1",
            MANAGER_ENVIRONMENT="DISPLAY=:9\nXAUTHORITY=" + authority,
            GRAPHICAL_ACTIVE="1"))
        self.assertTrue(self.service.exists())
        self.assertFalse(self.autostart.exists())

    def test_wayland_service_requires_matching_wayland_display(self):
        self.assert_installed(self.run_installer(
            XDG_SESSION_TYPE="wayland", WAYLAND_DISPLAY="wayland-2",
            MANAGER_AVAILABLE="1", MANAGER_ENVIRONMENT="WAYLAND_DISPLAY=wayland-2",
            GRAPHICAL_ACTIVE="1"))
        self.assertTrue(self.service.exists())

    def test_switching_to_autostart_disables_old_service_without_stopping_it(self):
        self.service.parent.mkdir(parents=True)
        self.service.write_text("old unit")
        wants = self.service.parent / "graphical-session.target.wants"
        wants.mkdir()
        link = wants / "cornernote.service"
        link.symlink_to(self.service)
        self.assert_installed(self.run_installer())
        self.assertIn("systemctl --user disable cornernote.service", self.commands)
        self.assertFalse(link.exists())
        self.assertTrue(self.autostart.exists())


if __name__ == "__main__":
    unittest.main()

"""Tailscale (opt-in, both modes): its cluster.yml section and .env key, what the role and the user guide get, and
the role's decisions run with real Ansible on this computer against a FAKE `tailscale` command (a stub that prints a
chosen `tailscale status --json`; the state folder is a temporary folder). The install and the join itself are not
run here."""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml

from nanohpc.config import check_config, load_config
from nanohpc.deploy import site_data

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "cluster.yml"
MONITOR_EXAMPLE = ROOT / "examples" / "monitor.yml"
ROLES = ROOT / "src/nanohpc/ansible/roles"
PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"

JOINED = {"BackendState": "Running", "Self": {"HostName": "gpu1", "Tags": ["tag:cluster"]}}
NOT_LOGGED_IN = {"BackendState": "NeedsLogin", "Self": {"HostName": "gpu1"}}
RUNNING_WITHOUT_TAG = {"BackendState": "Running", "Self": {"HostName": "gpu1"}}


def example(path: Path) -> dict[str, Any]:
    """An example cluster.yml as a mapping."""
    return copy.deepcopy(yaml.safe_load(path.read_text()))


class TailscaleConfigTest(unittest.TestCase):
    """Off unless cluster.yml turns it on; the auth key is read from .env, never from cluster.yml."""

    def test_off_by_default_in_both_modes(self) -> None:
        for raw in (example(EXAMPLE), example(MONITOR_EXAMPLE)):
            raw.pop("tailscale", None)
            config, errors = check_config(raw)
            self.assertEqual(errors, [])
            self.assertEqual(config["tailscale"], {"enabled": False, "tag": "tag:cluster", "login_address": None})

    def test_bad_values_are_named(self) -> None:
        for value, field in (
            ({"enabled": "yes"}, "tailscale.enabled"),
            ({"tag": "cluster"}, "tailscale.tag"),
            ({"login_address": "not a name"}, "tailscale.login_address"),
            ({"auth_key": "tskey-auth-x"}, "tailscale.auth_key"),
        ):
            with self.subTest(value=value):
                raw = example(EXAMPLE)
                raw["tailscale"] = value
                _, errors = check_config(raw)
                self.assertTrue(any(error.startswith(field) for error in errors), errors)

    def test_the_auth_key_comes_from_env(self) -> None:
        raw = example(EXAMPLE)
        raw["tailscale"] = {"enabled": True}
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "cluster.yml").write_text(yaml.safe_dump(raw))
            # Not needed to validate: machines already in the tailnet need no key.
            config, errors = load_config(Path(folder) / "cluster.yml", True, False)
            self.assertEqual(errors, [])
            self.assertIsNone(config["secrets"]["tailscale_auth_key"])
            (Path(folder) / ".env").write_text("NANOHPC_TAILSCALE_AUTH_KEY=tskey-auth-abc123-DEF\n")
            config, errors = load_config(Path(folder) / "cluster.yml", True, False)
            self.assertEqual(errors, [])
            self.assertEqual(config["secrets"]["tailscale_auth_key"], "tskey-auth-abc123-DEF")
            (Path(folder) / ".env").write_text("NANOHPC_TAILSCALE_AUTH_KEY=tskey-api-abc\n")
            _, errors = load_config(Path(folder) / "cluster.yml", True, False)
            self.assertTrue(any("NANOHPC_TAILSCALE_AUTH_KEY" in error for error in errors), errors)

    def test_the_user_guide_names_the_tailscale_address(self) -> None:
        raw = example(EXAMPLE)
        config, _ = check_config(raw)
        self.assertNotIn("tailscale_note", site_data(config))
        raw["tailscale"] = {"enabled": True, "login_address": "front.example-tailnet.ts.net"}
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        note = site_data(config)["tailscale_note"]
        self.assertIn("https://tailscale.com/download", note)
        self.assertIn("ssh USER@front.example-tailnet.ts.net", note)


class TailscaleRoleTest(unittest.TestCase):
    """A machine already in the tailnet with its tag is left alone; a machine to join needs the key and no old
    state."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="tailscale-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "var-lib-tailscale"

    def run_role(self, status: dict[str, Any] | None, key: str | None) -> subprocess.CompletedProcess[str]:
        """Run the role as a dry run on this computer with the FAKE command (None: no Tailscale installed)."""
        fake = self.root / "tailscale"
        body = f"print({json.dumps(status)!r})" if status is not None else "sys.exit('tailscale: command not found')"
        fake.write_text(
            f"#!{sys.executable}\nimport sys\nassert sys.argv[1:] == ['status', '--json'], sys.argv\n{body}\n"
        )
        fake.chmod(0o755)
        play = {
            "hosts": "gpu1",
            "gather_facts": False,
            "vars": {
                "tailscale_command": str(fake),
                "tailscale_state_dir": str(self.state_dir),
                "tailscale_key_on_machine": str(self.root / "key"),
                "nanohpc": {"tailscale": {"enabled": True, "tag": "tag:cluster"}},
                "nanohpc_secrets": {"tailscale_auth_key": key},
            },
            "tasks": [{"ansible.builtin.include_role": {"name": "tailscale"}}],
        }
        (self.root / "play.yml").write_text(yaml.safe_dump([play]))
        return subprocess.run(
            [str(PLAYBOOK), "--check", "-i", "gpu1,", "-c", "local", "-e", f"ansible_python_interpreter={sys.executable}",
             str(self.root / "play.yml")],
            capture_output=True, text=True, check=False, env=os.environ | {"ANSIBLE_ROLES_PATH": str(ROLES)},
        )  # fmt: skip

    def test_a_joined_machine_needs_no_key_and_changes_nothing(self) -> None:
        result = self.run_role(JOINED, None)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"gpu1\s*:\s*ok=\d+\s+changed=0\s+unreachable=0\s+failed=0")

    def test_a_machine_to_join_without_the_key_fails_clearly(self) -> None:
        for status in (NOT_LOGGED_IN, RUNNING_WITHOUT_TAG, None):
            with self.subTest(status=status):
                result = self.run_role(status, None)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("NANOHPC_TAILSCALE_AUTH_KEY", result.stdout)

    def test_old_state_stops_before_any_change_and_hides_the_key(self) -> None:
        self.state_dir.mkdir()
        (self.state_dir / "tailscaled.state").write_text("{}")
        result = self.run_role(NOT_LOGGED_IN, "tskey-auth-SECRETVALUE123")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("move it aside", result.stdout)
        self.assertRegex(result.stdout, r"gpu1\s*:\s*ok=\d+\s+changed=0")
        self.assertNotIn("SECRETVALUE123", result.stdout + result.stderr)

    def test_the_join_options_and_the_key_handling(self) -> None:
        tasks = yaml.safe_load((ROLES / "tailscale/tasks/main.yml").read_text())
        join = next(task for task in tasks if "block" in task)
        block = next(task for task in join["block"] if "always" in task)
        argv = next(task for task in block["block"] if "ansible.builtin.command" in task)["ansible.builtin.command"]
        for option in ("--advertise-tags={{ nanohpc.tailscale.tag }}", "--accept-dns=false"):
            self.assertIn(option, argv["argv"])
        self.assertIn("--hostname={{ inventory_hostname }}", argv["argv"])
        copy_key = next(task for task in block["block"] if "ansible.builtin.copy" in task)
        self.assertEqual(copy_key["ansible.builtin.copy"]["mode"], "0600")
        self.assertIs(copy_key["no_log"], True)
        self.assertEqual(block["always"][0]["ansible.builtin.file"]["state"], "absent")

    def test_every_deploy_runs_it_when_on(self) -> None:
        for name in ("site.yml", "monitor.yml", "partial.yml"):
            plays = yaml.safe_load((ROOT / "src/nanohpc/ansible" / name).read_text())
            play = next(play for play in plays if play["name"].startswith("Tailscale"))
            self.assertEqual(play["tasks"][0]["ansible.builtin.include_role"]["name"], "tailscale")
            self.assertEqual(play["tasks"][0]["when"], "nanohpc.tailscale.enabled")


if __name__ == "__main__":
    unittest.main()

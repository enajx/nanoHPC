"""Weekly service restarts: every Sunday at 03:00 each machine restarts the services still running an old program,
so installed security updates take effect; no reboot, no job or SSH session stopped, and mariadb, slurmdbd and
slurmctld last, in that order. Mocked: needrestart, systemctl, sshd, scontrol and sacctmgr are fake programs."""

import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / "src/nanohpc/files/nanohpc-service-restarts"
ROLE = ROOT / "src/nanohpc/ansible/roles/service_restarts"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())

# What `needrestart -b` prints after a week of security updates.
NEEDRESTART = """NEEDRESTART-VER: 3.5
NEEDRESTART-KCUR: 5.15.0-202-generic
NEEDRESTART-KEXP: 5.15.0-204-generic
NEEDRESTART-KSTA: 3
NEEDRESTART-SVC: slurmctld.service
NEEDRESTART-SVC: nginx.service
NEEDRESTART-SVC: mariadb.service
NEEDRESTART-SVC: slurmd.service
NEEDRESTART-SVC: ssh.service
NEEDRESTART-SVC: slurmdbd.service
NEEDRESTART-SVC: docker.service
NEEDRESTART-SVC: nfs-mountd.service
NEEDRESTART-SVC: systemd-logind.service
NEEDRESTART-SVC: user@1001.service
NEEDRESTART-SVC: nanohpc-backup.service
NEEDRESTART-SVC: nvidia-persistenced.service
NEEDRESTART-SVC: systemd-manager
NEEDRESTART-SESS: alice @ session #12
"""
SAFE = ["nginx.service", "slurmd.service", "ssh.service", "mariadb.service", "slurmdbd.service", "slurmctld.service"]


class ServiceRestartsTest(unittest.TestCase):
    """The restart command, run against fake programs with the role's skip list."""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="service-restarts-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.directory)], check=True)
        self.log = self.directory / "calls.log"
        self.textfile = self.directory / "textfile"
        self.textfile.mkdir()
        self.fake("needrestart", f"cat <<'EOF'\n{NEEDRESTART}EOF")
        # nanohpc-backup is a one-shot service running right now; the rest are long-running.
        self.fake(
            "systemctl",
            'if [ "$1" = show ]; then case "$2" in nanohpc-backup.service) echo oneshot;; *) echo simple;; esac;'
            ' exit 0; fi\ncase "$2" in nginx.service) [ -n "$FAIL_NGINX" ] && exit 1;; esac; exit 0',
        )
        self.fake("sshd", 'exit "${SSHD_EXIT:-0}"')
        # sacctmgr answers from its SACCT_OK_AFTER-th call on; "never" means it never answers.
        self.fake(
            "sacctmgr",
            f'n=$(grep -c "^sacctmgr " "{self.log}"); [ "${{SACCT_OK_AFTER:-1}}" != never ]'
            ' && [ "$n" -ge "${SACCT_OK_AFTER:-1}" ]',
        )
        self.fake(
            "scontrol",
            'printf "PartitionName=main State=%s\\nPartitionName=interactive State=UP\\n" "${MAIN_STATE:-UP}"',
        )

    def fake(self, name: str, body: str) -> None:
        """A fake program that logs its arguments and runs the given shell body."""
        path = self.directory / name
        path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n{body}\n')
        path.chmod(0o755)

    def run_restarts(self, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        """Run the real command with the role's skip list."""
        arguments = [sys.executable, str(COMMAND), "--textfile", str(self.textfile)]
        for name in ("needrestart", "systemctl", "sshd", "scontrol", "sacctmgr"):
            arguments += [f"--{name}", str(self.directory / name)]
        arguments += ["--sacctmgr-timeout", "1", "--sacctmgr-pause", "0.1"]
        for pattern in DEFAULTS["service_restarts_skip"]:
            arguments += ["--skip", pattern]
        return subprocess.run(
            arguments, text=True, capture_output=True, check=False, env={"PATH": "/usr/bin:/bin", **env}
        )

    def restarted(self) -> list[str]:
        return [line.split()[2] for line in self.log.read_text().splitlines() if line.startswith("systemctl restart ")]

    def metrics(self) -> str:
        return (self.textfile / "service-restarts.prom").read_text()

    def test_restarts_only_safe_services_with_the_database_ones_last_in_order(self) -> None:
        """Docker, NFS, sessions, NVIDIA and running one-shot services are left alone; mariadb, slurmdbd, slurmctld
        come last in that order, whatever order needrestart lists."""
        result = self.run_restarts({})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.restarted(), SAFE)
        self.assertIn("cluster_service_restarts_restarted 6\n", self.metrics())
        self.assertIn("cluster_service_restarts_last_run_seconds ", self.metrics())
        self.assertNotIn("cluster_service_restarts_failed{", self.metrics())

    def test_ssh_is_not_restarted_when_its_settings_are_broken(self) -> None:
        """sshd -t must pass first, or a restart could lock everyone out; the run then fails."""
        result = self.run_restarts({"SSHD_EXIT": "1"})
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("ssh.service", self.restarted())
        self.assertIn('cluster_service_restarts_failed{service="ssh.service"} 1', self.metrics())

    def test_slurmctld_is_left_alone_while_a_partition_is_paused(self) -> None:
        """A slurmctld restart sets every partition UP from slurm.conf, which would end a pause."""
        result = self.run_restarts({"MAIN_STATE": "DOWN"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("slurmctld.service", self.restarted())
        self.assertIn("partitions not UP: main", result.stdout)

    def test_slurmctld_waits_for_slurmdbd_that_never_answers(self) -> None:
        """No slurmctld restart while sacctmgr gets no answer; the run says why, records it and exits 1."""
        result = self.run_restarts({"SACCT_OK_AFTER": "never"})
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("slurmctld.service", self.restarted())
        self.assertIn("FAILED: slurmctld.service not restarted: slurmdbd did not answer", result.stdout)
        self.assertIn('cluster_service_restarts_failed{service="slurmctld.service"} 1', self.metrics())

    def test_slurmctld_restarts_once_slurmdbd_answers_on_a_later_try(self) -> None:
        result = self.run_restarts({"SACCT_OK_AFTER": "2"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.restarted()[-1], "slurmctld.service")
        self.assertEqual(self.log.read_text().count("sacctmgr show cluster"), 2)

    def test_a_failed_restart_is_recorded_and_fails_the_run(self) -> None:
        """No silent failure: the others still restart, the failed one is named in the metrics, the run exits 1."""
        result = self.run_restarts({"FAIL_NGINX": "1"})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.restarted(), SAFE)
        self.assertIn("cluster_service_restarts_restarted 5\n", self.metrics())
        self.assertIn('cluster_service_restarts_failed{service="nginx.service"} 1', self.metrics())


class RoleTest(unittest.TestCase):
    """needrestart only lists after apt, the timer runs on Sunday at 03:00, and nothing reboots."""

    def setUp(self) -> None:
        self.tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())

    def task(self, name: str) -> dict:
        return next(task for task in self.tasks if task["name"] == name)

    def units(self) -> dict[str, str]:
        content = self.task("Install the weekly restart service and its Sunday timer")["ansible.builtin.copy"][
            "content"
        ]
        environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
        environment.filters["quote"] = shlex.quote  # as Ansible's quote filter
        template = environment.from_string(content)
        return {item: template.render(item=item, **DEFAULTS) for item in ("service", "timer")}

    def test_needrestart_installs_and_runs_after_apt_without_restarting_anything(self) -> None:
        self.assertEqual(
            self.task("Install needrestart, which finds the services still running an old program")["environment"],
            {"NEEDRESTART_SUSPEND": "1"},
        )
        settings = self.task("Let needrestart only list after apt installs updates")["ansible.builtin.copy"]["content"]
        self.assertIn("$nrconf{restart} = 'l';", settings)

    def test_the_service_passes_the_skip_list_and_the_timer_runs_on_sunday(self) -> None:
        units = self.units()
        start = next(line for line in units["service"].splitlines() if line.startswith("ExecStart="))
        arguments = shlex.split(start.removeprefix("ExecStart="))
        skips = [arguments[index + 1] for index, word in enumerate(arguments) if word == "--skip"]
        self.assertEqual(skips, DEFAULTS["service_restarts_skip"])
        self.assertIn("--sacctmgr-timeout 120", start)
        self.assertIn("TimeoutStartSec=30min", units["service"])
        self.assertIn("OnCalendar=Sun *-*-* 03:00:00", units["timer"])

    def test_nothing_reboots(self) -> None:
        role = "\n".join(path.read_text() for path in ROLE.rglob("*") if path.is_file()) + COMMAND.read_text()
        for word in ("systemctl reboot", "shutdown", "Automatic-Reboot", "kexec"):
            self.assertNotIn(word, role)


if __name__ == "__main__":
    unittest.main()

"""Retries for slurmctld and slurmdbd after a failure: once a minute for the first hour, then once an hour up to
24 hours, then once a day up to a week after the unit went down, then no more tries.
Mocked: systemctl and sacctmgr are fakes that keep each unit's state in a file and record calls; the clock is --now."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / "src/nanohpc/files/nanohpc-slurm-service-retry"
MINUTE = 60
HOUR = 3600
DAY = 86400
T0 = 1_800_000_000


class RetryTest(unittest.TestCase):
    """The retry command, run against a fake systemctl at chosen times."""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="service-retry-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.directory)], check=True)
        self.log = self.directory / "calls.log"
        self.state = self.directory / "state.json"
        self.systemctl = self.directory / "systemctl"
        # Each unit's ActiveState is in a file named after it. A start fails (unit failed, exit 1) unless a
        # "<unit>.ok" file exists; reset-failed leaves the unit inactive.
        d = self.directory
        self.systemctl.write_text(
            f'#!/bin/sh\necho "$*" >> "{self.log}"\n'
            'case "$1" in\n'
            f'  show) cat "{d}/$2.state" 2>/dev/null || echo inactive;;\n'
            f'  reset-failed) echo inactive > "{d}/$2.state";;\n'
            f'  start) if [ -f "{d}/$2.ok" ]; then echo active > "{d}/$2.state"; else echo failed > "{d}/$2.state";'
            ' echo "Job for $2 failed." >&2; exit 1; fi;;\n'
            "esac\n"
        )
        self.systemctl.chmod(0o755)
        # sacctmgr answers (slurmdbd listens) while "sacct.ok" exists, or from its Nth call when "sacct.after" holds N.
        self.sacctmgr = self.directory / "sacctmgr"
        self.sacctmgr.write_text(
            f'#!/bin/sh\necho "sacctmgr $*" >> "{self.log}"\n'
            f'[ -f "{d}/sacct.ok" ] && exit 0\n'
            f'if [ -f "{d}/sacct.after" ]; then n=$(grep -c "^sacctmgr " "{self.log}"); [ "$n" -ge "$(cat "{d}/sacct.after")" ] && exit 0; fi\n'
            'echo "Connection refused" >&2; exit 1\n'
        )
        self.sacctmgr.chmod(0o755)
        (d / "sacct.ok").write_text("")
        self.marker = d / "fenced"

    def set_state(self, unit: str, state: str) -> None:
        (self.directory / f"{unit}.state").write_text(f"{state}\n")

    def starts_ok(self, unit: str) -> None:
        (self.directory / f"{unit}.ok").write_text("")

    def retry(self, now: int) -> subprocess.CompletedProcess[str]:
        """Run the real command once at the given time; it must never fail because a start failed."""
        result = subprocess.run(
            [
                sys.executable,
                str(COMMAND),
                "--systemctl",
                str(self.systemctl),
                "--state",
                str(self.state),
                "--marker",
                str(self.marker),
                "--sacctmgr",
                str(self.sacctmgr),
                "--sacctmgr-timeout",
                "0.5",
                "--sacctmgr-pause",
                "0.1",
                "--unit",
                "slurmdbd.service",
                "--unit",
                "slurmctld.service",
                "--now",
                str(now),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def starts(self, unit: str) -> int:
        if not self.log.exists():
            return 0
        return self.log.read_text().splitlines().count(f"start {unit}")

    def test_failed_unit_is_retried_in_the_first_minute(self) -> None:
        self.set_state("slurmctld.service", "failed")
        result = self.retry(T0)
        self.assertEqual(
            self.log.read_text().splitlines()[-2:], ["reset-failed slurmctld.service", "start slurmctld.service"]
        )
        self.assertEqual(self.starts("slurmdbd.service"), 0)
        self.assertIn("slurmctld.service", result.stdout)
        self.assertIn("failed", result.stdout)

    def test_not_retried_twice_in_the_same_minute(self) -> None:
        self.set_state("slurmctld.service", "failed")
        self.retry(T0)
        self.retry(T0 + 20)
        self.assertEqual(self.starts("slurmctld.service"), 1)
        self.retry(T0 + MINUTE)
        self.assertEqual(self.starts("slurmctld.service"), 2)

    def test_after_two_hours_down_tried_once_an_hour(self) -> None:
        self.set_state("slurmctld.service", "failed")
        self.retry(T0)
        self.retry(T0 + 2 * HOUR)
        self.retry(T0 + 2 * HOUR + MINUTE)
        self.retry(T0 + 2 * HOUR + 30 * MINUTE)
        self.assertEqual(self.starts("slurmctld.service"), 2)
        self.retry(T0 + 3 * HOUR)
        self.assertEqual(self.starts("slurmctld.service"), 3)

    def test_after_two_days_down_tried_once_a_day(self) -> None:
        self.set_state("slurmctld.service", "failed")
        self.retry(T0)
        self.retry(T0 + 2 * DAY)
        self.retry(T0 + 2 * DAY + HOUR)
        self.retry(T0 + 2 * DAY + 12 * HOUR)
        self.assertEqual(self.starts("slurmctld.service"), 2)
        self.retry(T0 + 3 * DAY)
        self.assertEqual(self.starts("slurmctld.service"), 3)

    def test_after_eight_days_down_never_tried_and_said_once(self) -> None:
        self.set_state("slurmctld.service", "failed")
        self.retry(T0)
        first = self.retry(T0 + 8 * DAY)
        second = self.retry(T0 + 9 * DAY)
        self.assertEqual(self.starts("slurmctld.service"), 1)
        self.assertIn("slurmctld.service", first.stdout)
        self.assertIn("stopped trying", first.stdout)
        self.assertNotIn("stopped trying", second.stdout)

    def test_an_inactive_unit_is_never_started(self) -> None:
        """An admin's stop, the fence and the masked units on a backup front node all leave the unit inactive."""
        self.set_state("slurmctld.service", "inactive")
        self.set_state("slurmdbd.service", "inactive")
        self.retry(T0)
        self.retry(T0 + MINUTE)
        self.assertEqual(self.starts("slurmctld.service") + self.starts("slurmdbd.service"), 0)

    def test_admin_reset_failed_stops_the_retries(self) -> None:
        self.set_state("slurmctld.service", "failed")
        self.retry(T0)
        self.set_state("slurmctld.service", "inactive")  # systemctl reset-failed slurmctld
        self.retry(T0 + MINUTE)
        self.retry(T0 + 2 * MINUTE)
        self.assertEqual(self.starts("slurmctld.service"), 1)

    def test_state_is_cleared_once_active(self) -> None:
        """A unit that came back and fails again a week later starts a new week of tries."""
        self.set_state("slurmdbd.service", "failed")
        self.starts_ok("slurmdbd.service")
        self.retry(T0)
        self.assertEqual(self.starts("slurmdbd.service"), 1)
        self.retry(T0 + MINUTE)  # active now: nothing remembered
        self.assertNotIn("slurmdbd.service", self.state.read_text())
        self.set_state("slurmdbd.service", "failed")
        self.retry(T0 + 8 * DAY)
        self.assertEqual(self.starts("slurmdbd.service"), 2)

    def test_slurmdbd_is_tried_before_slurmctld(self) -> None:
        self.set_state("slurmctld.service", "failed")
        self.set_state("slurmdbd.service", "failed")
        self.retry(T0)
        starts = [line for line in self.log.read_text().splitlines() if line.startswith("start ")]
        self.assertEqual(starts, ["start slurmdbd.service", "start slurmctld.service"])

    def test_nothing_is_tried_while_fenced_and_fenced_time_does_not_count(self) -> None:
        """A front node that booted fenced has both units failed (ExecStartPre); switching back loads new Slurm
        state and accounting data while they are down, so no try may come in between."""
        self.set_state("slurmctld.service", "failed")
        self.set_state("slurmdbd.service", "failed")
        self.marker.write_text("another machine is the active front node\n")
        first = self.retry(T0)
        second = self.retry(T0 + 8 * DAY)
        self.assertEqual(self.starts("slurmctld.service") + self.starts("slurmdbd.service"), 0)
        self.assertIn("fenced", first.stdout)
        self.assertNotIn("fenced", second.stdout)
        self.marker.unlink()
        self.retry(T0 + 8 * DAY + MINUTE)  # a new week starts at the release, not at the boot
        self.assertEqual(self.starts("slurmctld.service"), 1)
        self.assertEqual(self.starts("slurmdbd.service"), 1)

    def test_slurmctld_waits_until_slurmdbd_answers(self) -> None:
        """slurmdbd is Type=simple: its start returns before it listens, and slurmctld must not start before."""
        self.set_state("slurmctld.service", "failed")
        self.set_state("slurmdbd.service", "failed")
        (self.directory / "sacct.ok").unlink()
        (self.directory / "sacct.after").write_text("3\n")
        self.retry(T0)
        calls = self.log.read_text().splitlines()
        self.assertEqual(calls.count("sacctmgr show cluster"), 3)
        self.assertLess(calls.index("start slurmdbd.service"), calls.index("sacctmgr show cluster"))
        self.assertLess(
            len(calls) - 1 - calls[::-1].index("sacctmgr show cluster"), calls.index("start slurmctld.service")
        )

    def test_slurmctld_is_not_started_and_the_try_not_counted_when_slurmdbd_never_answers(self) -> None:
        self.set_state("slurmctld.service", "failed")
        (self.directory / "sacct.ok").unlink()
        result = self.retry(T0)
        self.assertEqual(self.starts("slurmctld.service"), 0)
        self.assertIn("slurmctld.service: not started: slurmdbd does not answer", result.stdout)
        (self.directory / "sacct.ok").write_text("")
        self.retry(T0 + 20)  # same minute, but the round above did not count as a try
        self.assertEqual(self.starts("slurmctld.service"), 1)


class RoleTest(unittest.TestCase):
    """The slurm_controller role runs the command every minute with the fence marker and both units in order."""

    def test_role_runs_the_retry_every_minute(self) -> None:
        tasks = (ROOT / "src/nanohpc/ansible/roles/slurm_controller/tasks/main.yml").read_text()
        self.assertIn("--marker /var/lib/nanohpc-front-fence/fenced", tasks)
        self.assertIn("--unit slurmdbd.service --unit slurmctld.service", tasks)
        self.assertIn("OnCalendar=*-*-* *:*:00", tasks)
        self.assertIn("name: nanohpc-slurm-service-retry.timer", tasks)


if __name__ == "__main__":
    unittest.main()

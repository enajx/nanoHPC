"""The Sunday report on the weekly service restart, sent privately to each admin with a slack_id.

Driven through the real nanohpc-restart-report command. Mocked: journalctl and systemctl are shell scripts, and
Prometheus and the Slack Web API are local HTTP servers.
"""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / "src/nanohpc/files/nanohpc-restart-report"
SUNDAY = datetime(2026, 12, 6, 4, 0).astimezone()
RUN = datetime(2026, 12, 6, 3, 5).astimezone().timestamp()
FINE = [
    "restarted: cron.service",
    "left alone (skip list): docker.service",
    "restarted: mariadb.service",
    "restarted: slurmdbd.service",
    "restarted: slurmctld.service",
    "4 restarted, 0 failed",
]


class FakeServers:
    """Prometheus answers the metrics query and the up-machines query; Slack records chat.postMessage calls."""

    def __init__(self) -> None:
        self.series: list[dict] = []
        self.up: list[str] = []
        self.calls: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                query = parse_qs(urlparse(self.path).query)["query"][0]
                result = (
                    outer.series
                    if "cluster_service_restarts_" in query
                    else [{"metric": {"machine": name}, "value": [0, "1"]} for name in outer.up]
                )
                body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": result}})
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body.encode())

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.calls.append({"path": self.path, "auth": self.headers["Authorization"], **body})
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True}).encode())

            def log_message(self, *args: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class RestartReportTests(unittest.TestCase):
    """One private message to each admin every Sunday, also when all is fine, ending with "Nothing to do." or
    "To do:"."""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="restart-report-"))
        self.addCleanup(subprocess.run, ["rm", "-rf", str(self.directory)], check=True)
        self.fake = FakeServers()
        self.addCleanup(self.fake.stop)
        self.token = self.directory / "bot-token"
        self.token.write_text("xoxb-test-token\n")
        self.journalctl = self.directory / "journalctl"
        # Prints the journal of the unit after -u from <unit>.log; records its arguments.
        self.journalctl.write_text(
            f'#!/bin/sh\necho "$@" >> {self.directory}/journalctl.args\n'
            'while [ $# -gt 0 ]; do [ "$1" = -u ] && unit=$2; shift; done\n'
            f"cat {self.directory}/$unit.log 2>/dev/null || true\n"
        )
        self.journalctl.chmod(0o755)
        self.systemctl = self.directory / "systemctl"
        # `systemctl is-active UNIT`: the word in state-UNIT, else active.
        self.systemctl.write_text(
            f'#!/bin/sh\nstate=$(cat {self.directory}/state-$2 2>/dev/null || echo active)\necho $state\n[ "$state" = active ]\n'
        )
        self.systemctl.chmod(0o755)
        self.journal("nanohpc-service-restarts.service", FINE)
        # gpu3 is offline or under maintenance: the up query leaves it out.
        self.fake.up = ["front", "gpu1", "gpu2"]
        self.fake.series = self.ran({"front": 4, "gpu1": 2, "gpu2": 0})

    def journal(self, unit: str, lines: list[str]) -> None:
        (self.directory / f"{unit}.log").write_text("".join(f"{line}\n" for line in lines))

    def ran(self, counts: dict[str, int]) -> list[dict]:
        """Prometheus series for machines that ran today, with their restart counts."""

        def series(name: str, machine: str, value: float) -> dict:
            metric = {"__name__": f"cluster_service_restarts_{name}", "machine": machine}
            return {"metric": metric, "value": [SUNDAY.timestamp(), str(value)]}

        return [series("last_run_seconds", name, RUN) for name in counts] + [
            series("restarted", name, count) for name, count in counts.items()
        ]

    def command(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        base = [sys.executable, str(COMMAND), "--cluster", "lab", "--front", "front", "--to", "U111", "--to", "U222"]
        base += ["--bot-token-file", str(self.token), "--slack-api", self.fake.url]
        return subprocess.run([*base, *arguments], text=True, capture_output=True, check=False)

    def report(self) -> str:
        """Run the report at Sunday 04:00 and return the private message both admins got."""
        result = self.command(
            *("--since", "03:00", "--now", SUNDAY.isoformat(), "--journalctl", str(self.journalctl)),
            *("--systemctl", str(self.systemctl), "--prometheus", self.fake.url),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([call["channel"] for call in self.fake.calls], ["U111", "U222"])
        self.assertEqual({call["path"] for call in self.fake.calls}, {"/chat.postMessage"})
        self.assertEqual({call["auth"] for call in self.fake.calls}, {"Bearer xoxb-test-token"})
        self.assertEqual(self.fake.calls[0]["text"], self.fake.calls[1]["text"])
        return self.fake.calls[0]["text"]

    def test_all_fine(self) -> None:
        text = self.report()
        self.assertTrue(text.startswith("[lab] Weekly service restart, 6 Dec:"), text)
        self.assertIn("front: ran, 4 restarted, 0 failed.", text)
        self.assertIn("Restarted: mariadb, slurmdbd, slurmctld (in order).", text)
        self.assertIn("mariadb, slurmdbd and slurmctld are active", text)
        self.assertIn("ran on gpu1 (2 restarted), gpu2 (0 restarted)", text)
        self.assertTrue(text.endswith("\nNothing to do."), text)
        arguments = (self.directory / "journalctl.args").read_text()
        self.assertIn("-u nanohpc-service-restarts.service --since 2026-12-06 03:00:00", arguments)
        self.assertIn("-u nanohpc-slurm-service-retry.service --since 2026-12-06 03:00:00", arguments)

    def test_problems_are_listed_as_to_do(self) -> None:
        """Wrong order, a failed restart, slurmctld down now, a retry, and a machine that did not run."""
        failed = "FAILED: nginx.service: Job failed"
        self.journal(
            "nanohpc-service-restarts.service",
            ["restarted: mariadb.service", "restarted: slurmctld.service", "restarted: slurmdbd.service", failed,
             "3 restarted, 1 failed"],
        )  # fmt: skip
        (self.directory / "state-slurmctld.service").write_text("failed\n")
        retry = "slurmctld.service: failed 2 min ago, trying to start it"
        self.journal("nanohpc-slurm-service-retry.service", [retry, "slurmctld.service: start failed: boom"])
        self.fake.series = [
            *self.ran({"front": 3, "gpu1": 2}),
            {"metric": {"__name__": "cluster_service_restarts_failed", "machine": "gpu1", "service": "ssh.service"},
             "value": [SUNDAY.timestamp(), "1"]},
        ]  # fmt: skip
        text = self.report()
        self.assertIn(f"   {failed}", text)
        self.assertIn(f"   {retry}", text)
        todo = text.split("\nTo do:\n")[1]
        for item in (
            "FAILED restart of nginx.service on front: check journalctl -u nanohpc-service-restarts on front",
            "mariadb, slurmdbd, slurmctld were restarted in the wrong order on front",
            "slurmctld is not running on front: check journalctl -u slurmctld",
            "slurmctld crashed after the restart",
            "FAILED restart of ssh.service on gpu1: check journalctl -u nanohpc-service-restarts on gpu1",
            "gpu2 did not run the service restart",
        ):
            self.assertIn(item, todo)
        self.assertNotIn("gpu3", text)

    def test_no_run_found(self) -> None:
        self.journal("nanohpc-service-restarts.service", [])
        text = self.report()
        self.assertIn("front: no run found since 03:00.", text)
        self.assertIn("No service restart ran on front since 03:00", text.split("To do:")[1])

    def test_a_failed_report_still_reaches_the_admins(self) -> None:
        """OnFailure= sends this instead when the report itself fails (no silent failure)."""
        result = self.command("--failed")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (
            "[lab] The Sunday service restart report failed on front, so this week's restart was not checked. "
            "Details: journalctl -u nanohpc-restart-report on front."
        )
        self.assertEqual(
            [(call["channel"], call["text"]) for call in self.fake.calls], [("U111", text), ("U222", text)]
        )


class RestartReportDeployTests(unittest.TestCase):
    """The alerts role sends the report to the admins that have a slack_id, only with Slack and a bot token."""

    def setUp(self) -> None:
        self.tasks = yaml.safe_load((ROOT / "src/nanohpc/ansible/roles/alerts/tasks/main.yml").read_text())

    def render(self, text: str, **variables: object) -> str:
        environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
        environment.filters["quote"] = lambda value: value
        return environment.from_string(text).render(**variables)

    def test_recipients_are_the_admins_with_a_slack_id(self) -> None:
        facts = next(task for task in self.tasks if task["name"] == "Name the admins who get the Sunday restart report")
        users = [{"name": "alice", "slack_id": "U111"}, {"name": "bob"}, {"name": "carol", "slack_id": "U333"}]
        nanohpc = {"users": users, "admins": ["alice", "bob"], "mode": "slurm", "alerts": {"slack": True}}
        values = facts["ansible.builtin.set_fact"]
        self.assertEqual(self.render(values["restart_report_to"], nanohpc=nanohpc), "['U111']")
        on = {"nanohpc": nanohpc, "nanohpc_secrets": {"slack_bot_token": "xoxb-1"}}
        self.assertEqual(self.render(values["restart_report_on"], **on), "True")
        self.assertEqual(self.render(values["restart_report_on"], **{**on, "nanohpc_secrets": {}}), "False")
        no_ids = {**nanohpc, "admins": ["bob"]}
        self.assertEqual(self.render(values["restart_report_on"], **{**on, "nanohpc": no_ids}), "False")

    def test_units(self) -> None:
        task = next(
            task for task in self.tasks if task["name"] == "Install the Sunday restart report's services and timer"
        )
        content = task["ansible.builtin.copy"]["content"]
        variables = {
            "nanohpc": {"cluster_name": "lab"},
            "inventory_hostname": "front",
            "restart_report_to": ["U111", "U222"],
        }
        units = {item: self.render(content, item=item, **variables) for item in task["loop"]}
        report = units["nanohpc-restart-report.service"]
        self.assertIn("OnFailure=nanohpc-restart-report-failed.service", report)
        self.assertIn("SupplementaryGroups=systemd-journal", report)
        self.assertIn(" --to U111 --to U222 --since 03:00 --now now ", report)
        self.assertIn(" --to U111 --to U222 --failed\n", units["nanohpc-restart-report-failed.service"])
        self.assertNotIn("OnFailure", units["nanohpc-restart-report-failed.service"])
        self.assertIn("OnCalendar=Sun *-*-* 04:00:00", units["nanohpc-restart-report.timer"])


if __name__ == "__main__":
    unittest.main()

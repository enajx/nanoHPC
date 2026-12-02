"""Tests for cluster.yml validation, driven through `nanohpc validate` and `check_config`."""

import copy
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from nanohpc.config import check_config, load_config

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "cluster.yml"
MINIMAL = ROOT / "examples" / "minimal.yml"
MONITOR = ROOT / "examples" / "monitor.yml"


def example() -> dict[str, Any]:
    """Return a fresh copy of the test-cluster example."""
    return copy.deepcopy(yaml.safe_load(EXAMPLE.read_text()))


class MachineGpuLimitTest(unittest.TestCase):
    """A machine can expose fewer GPUs to Slurm than it has fitted."""

    def test_limit_requires_a_reason_and_cannot_exceed_fitted_count(self) -> None:
        raw = example()
        gpu = raw["machines"]["gpu4"]["gpu"]
        gpu.update(limit=2, limit_reason="power limit")
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["machines"]["gpu4"]["gpu"], gpu)
        for limit, reason in [(5, "power limit"), (0, "power limit"), ("two", "power limit"), (2, None)]:
            changed = example()
            changed["machines"]["gpu4"]["gpu"]["limit"] = limit
            if reason is not None:
                changed["machines"]["gpu4"]["gpu"]["limit_reason"] = reason
            _, errors = check_config(changed)
            self.assertTrue(any("machines.gpu4.gpu" in error for error in errors), errors)
        capacity = example()
        capacity["machines"]["gpu4"]["gpu"].update(limit=2, limit_reason="power limit")
        capacity["policy"]["max_gpus_per_user"] = 9
        _, errors = check_config(capacity)
        self.assertTrue(any("policy.max_gpus_per_user 9 is more than the 8 GPUs" in error for error in errors), errors)


class BmcAddressTest(unittest.TestCase):
    """A machine can list the address of its BMC; it is optional and must be an address or host name."""

    def test_valid_and_unset(self) -> None:
        self.assertEqual(check_config(example())[1], [])
        raw = example()
        raw["machines"]["gpu4"]["bmc_address"] = "192.168.104.111"
        raw["machines"]["gpu2"]["bmc_address"] = "gpu2-bmc.example.org"
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["machines"]["gpu4"]["bmc_address"], "192.168.104.111")

    def test_invalid_values_are_rejected(self) -> None:
        for value in (
            "not an address!",
            "",
            7,
            "192.168.104.11",  # the machine's own address
            "192.168.104.12",  # another machine's address
            "127.0.0.1",
            "0.0.0.0",
            "255.255.255.255",
            "localhost",
            "gpu4",  # the machine's own name
            "gpu2",  # another machine's name
            "192.168.104.300",  # not an IPv4 address, not a host name
            "1.2.3",
        ):
            raw = example()
            raw["machines"]["gpu4"]["bmc_address"] = value
            _, errors = check_config(raw)
            self.assertTrue(any("machines.gpu4.bmc_address" in error for error in errors), (value, errors))


class BmcAliasTest(unittest.TestCase):
    """A BMC address cannot be one of the machines' aliases."""

    def test_alias_is_rejected(self) -> None:
        raw = example()
        raw["machines"]["gpu4"]["aliases"] = ["gpu4-alias"]
        raw["machines"]["gpu2"]["bmc_address"] = "GPU4-alias"
        _, errors = check_config(raw)
        self.assertTrue(any("machines.gpu2.bmc_address" in error for error in errors), errors)
        raw["machines"]["gpu4"]["bmc_address"] = "gpu4-alias"
        _, errors = check_config(raw)
        self.assertTrue(any("machines.gpu4.bmc_address" in error for error in errors), errors)


class MonitorConfigTest(unittest.TestCase):
    """Monitor configs describe machines and names, without Slurm or managed accounts."""

    def raw(self) -> dict[str, Any]:
        return {
            "cluster": {
                "name": "lab",
                "mode": "monitor",
                "monitor_host": "host",
                "website": {"hostname": "lab.example.org", "https": "letsencrypt"},
            },
            "machines": {"host": {"address": "192.168.1.10"}, "gpu1": {"address": "192.168.1.11"}},
            "users": ["alice", "bob"],
            "alerts": {"slack": False},
        }

    def test_monitor_defaults_and_empty_users(self) -> None:
        raw = self.raw()
        raw["users"] = []
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["users"], [])
        self.assertEqual(config["cluster"]["monitor_host"], "host")
        self.assertEqual(config["cluster"]["mode"], "monitor")
        self.assertEqual(config["machines"]["gpu1"]["aliases"], [])

    def test_monitor_rejects_slurm_settings_and_bad_host(self) -> None:
        raw = self.raw()
        raw["cluster"]["monitor_host"] = "missing"
        raw["partitions"] = {"main": {"max_time": "24:00:00"}}
        raw["machines"]["gpu1"]["roles"] = ["compute"]
        raw["users"] = [{"name": "alice", "uid": 2000}]
        _, errors = check_config(raw)
        self.assertTrue(any("cluster.monitor_host" in error for error in errors))
        self.assertTrue(any("partitions" in error for error in errors))
        self.assertTrue(any("machines.gpu1.roles" in error for error in errors))
        self.assertTrue(any("users[0]" in error for error in errors))

    def test_duplicate_names_and_addresses(self) -> None:
        raw = self.raw()
        raw["users"] = ["alice", "alice"]
        raw["machines"]["gpu1"]["address"] = "192.168.1.10"
        _, errors = check_config(raw)
        self.assertTrue(any("users[1]" in error for error in errors))
        self.assertTrue(any("machines.gpu1.address" in error for error in errors))


def run_validate(path: Path) -> subprocess.CompletedProcess[str]:
    """Run the installed `nanohpc validate` command on one file."""
    command = shutil.which("nanohpc")
    assert command is not None, "the nanohpc command is not installed in this environment"
    return subprocess.run([command, "validate", str(path)], capture_output=True, text=True, check=False)


class ValidateCommandTest(unittest.TestCase):
    """The command the administrator runs."""

    def test_examples_are_valid(self) -> None:
        for path in (EXAMPLE, MINIMAL, MONITOR):
            with self.subTest(path=path.name):
                result = run_validate(path)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("valid", result.stdout)

    def test_invalid_file_names_the_field_and_fails(self) -> None:
        config = example()
        del config["machines"]["gpu4"]["cpu"]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cluster.yml"
            path.write_text(yaml.safe_dump(config))
            result = run_validate(path)
        self.assertEqual(result.returncode, 1)
        self.assertIn("machines.gpu4.cpu is required", result.stderr)

    def test_all_errors_are_reported_together(self) -> None:
        config = example()
        del config["machines"]["gpu4"]["cpu"]
        config["machines"]["gpu2"]["memory_mb"] = 0
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cluster.yml"
            path.write_text(yaml.safe_dump(config))
            result = run_validate(path)
        self.assertEqual(result.returncode, 1)
        self.assertIn("machines.gpu4.cpu is required", result.stderr)
        self.assertIn("machines.gpu2.memory_mb must be a positive integer", result.stderr)


class UserCheckConfigTest(unittest.TestCase):
    """Tunnel exceptions name an existing account, a known program, and configured machines."""

    def test_default_and_valid_allow_entries(self) -> None:
        config, errors = check_config(example())
        self.assertEqual(errors, [])
        self.assertEqual(config["user_check"], {"allowed_tunnels": []})

        raw = example()
        entries = [
            {"user": "bob", "program": "cloudflared", "machines": ["front", "gpu4"]},
            {"user": "alice", "program": "code tunnel", "machines": ["gpu2"]},
            {"user": "bob", "program": "ssh -R", "machines": ["cpu1"]},
        ]
        raw["user_check"] = {"allowed_tunnels": entries}
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["user_check"]["allowed_tunnels"], entries)

    def test_bad_allow_entries_report_their_fields(self) -> None:
        raw = example()
        raw["user_check"] = {
            "allowed_tunnels": [
                {"user": "missing", "program": "cloudflared", "machines": ["front"]},
                {"user": "bob", "program": "unrecognized", "machines": ["front"]},
                {"user": "bob", "program": "ngrok", "machines": []},
                {"user": "bob", "program": "ngrok", "machines": ["nowhere"]},
                {"user": "bob", "program": "ngrok", "machines": ["front", "front"]},
            ]
        }
        _, errors = check_config(raw)
        for field in (
            "user_check.allowed_tunnels[0].user",
            "user_check.allowed_tunnels[1].program",
            "user_check.allowed_tunnels[2].machines",
            "user_check.allowed_tunnels[3].machines[0]",
            "user_check.allowed_tunnels[4].machines",
        ):
            self.assertTrue(any(error.startswith(field) for error in errors), (field, errors))

    def test_bad_section_and_entry_types_are_rejected(self) -> None:
        for value, field in (
            ({"allowed_tunnels": "bob:ngrok"}, "user_check.allowed_tunnels"),
            ({"allowed_tunnels": ["bob:ngrok"]}, "user_check.allowed_tunnels[0]"),
            ({"allowed_tunnels": [{"user": "bob", "program": "ngrok"}]}, "user_check.allowed_tunnels[0].machines"),
            (
                {"allowed_tunnels": [{"user": "bob", "program": "ngrok", "machines": "front"}]},
                "user_check.allowed_tunnels[0].machines",
            ),
            ({"not_a_setting": []}, "user_check.not_a_setting"),
        ):
            with self.subTest(value=value):
                raw = example()
                raw["user_check"] = value
                _, errors = check_config(raw)
                self.assertTrue(any(error.startswith(field) for error in errors), errors)


class FaqConfigTest(unittest.TestCase):
    """The administrator's own website FAQ entries: a question and an answer each, errors per field."""

    def test_default_and_valid_entries(self) -> None:
        config, errors = check_config(example())
        self.assertEqual(errors, [])
        self.assertEqual(config["faq"], [])

        raw = example()
        raw["faq"] = [{"question": "Who do I ask for an account?", "answer": "Write to the cluster admin."}]
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["faq"], raw["faq"])

    def test_bad_entries_report_their_fields(self) -> None:
        raw = example()
        raw["faq"] = [
            {"answer": "x"},
            {"question": "x"},
            {"question": " ", "answer": "x"},
            {"question": "x", "answer": 3},
            {"question": "x", "answer": "x", "extra": 1},
            "a question",
        ]
        _, errors = check_config(raw)
        for field in (
            "faq[0].question is required",
            "faq[1].answer is required",
            "faq[2].question must be non-empty text",
            "faq[3].answer must be non-empty text",
            "faq[4].extra is not a known field",
            "faq[5] must be a mapping",
        ):
            self.assertIn(field, errors)
        raw["faq"] = {"question": "x", "answer": "x"}
        _, errors = check_config(raw)
        self.assertIn("faq must be a list", errors)


class AnnouncementsConfigTest(unittest.TestCase):
    """Messages for the login banner: dates written either way in YAML, optional users, errors per field."""

    def test_default_and_valid_entries(self) -> None:
        config, errors = check_config(example())
        self.assertEqual(errors, [])
        self.assertEqual(config["announcements"], [])

        raw = example()
        # Unquoted dates come from YAML as dates; quoted ones as text. Both are kept as YYYY-MM-DD text.
        raw["announcements"] = yaml.safe_load(
            "- {message: New CUDA toolkit, show_from: 2026-10-20, until: '2026-10-22'}\n"
            "- {message: Please clean your home, show_from: '2026-10-20', until: 2026-10-20, users: [alice]}\n"
        )
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(
            config["announcements"],
            [
                {"message": "New CUDA toolkit", "show_from": "2026-10-20", "until": "2026-10-22"},
                {
                    "message": "Please clean your home",
                    "show_from": "2026-10-20",
                    "until": "2026-10-20",
                    "users": ["alice"],
                },
            ],
        )

    def test_bad_entries_report_their_fields(self) -> None:
        raw = example()
        raw["announcements"] = [
            {"show_from": "2026-10-20", "until": "2026-10-22"},
            {"message": "", "show_from": "2026-10-20", "until": "2026-10-22"},
            {"message": "x", "show_from": "20 Oct", "until": "2026-10-22"},
            {"message": "x", "show_from": "2026-10-23", "until": "2026-10-22"},
            {"message": "x", "show_from": "2026-10-20", "until": "2026-10-22", "users": ["nobody"]},
            {"message": "x", "show_from": "2026-10-20", "until": "2026-10-22", "users": "alice"},
            {"message": "x", "show_from": "2026-10-20", "until": "2026-10-22", "extra": 1},
            "a message",
            {"message": "x", "show_from": "2026-02-30", "until": "2026-03-01"},
        ]
        _, errors = check_config(raw)
        for field in (
            "announcements[0].message is required",
            "announcements[1].message",
            "announcements[2].show_from",
            "announcements[3].show_from",
            "announcements[4].users[0]",
            "announcements[5].users",
            "announcements[6].extra",
            "announcements[7]",
            "announcements[8].show_from",
        ):
            self.assertTrue(any(error.startswith(field) for error in errors), (field, errors))
        raw["announcements"] = {"message": "x"}
        self.assertIn("announcements must be a list", check_config(raw)[1])

    def test_impossible_unquoted_date_is_reported(self) -> None:
        """YAML would fail to read 2026-02-30 as a date; validation names the field instead."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cluster.yml"
            text = EXAMPLE.read_text().replace(
                "announcements: []", "announcements: [{message: x, show_from: 2026-02-30, until: 2026-03-01}]"
            )
            path.write_text(text)
            _, errors = load_config(path, False, False)
        self.assertTrue(any(error.startswith("announcements[0].show_from") for error in errors), errors)

    def test_monitor_mode_has_no_announcements(self) -> None:
        raw = yaml.safe_load(MONITOR.read_text())
        raw["announcements"] = []
        _, errors = check_config(raw)
        self.assertTrue(any("announcements" in error for error in errors), errors)


class TimeZoneConfigTest(unittest.TestCase):
    """An optional time zone for every machine; without it, machines keep their own."""

    def test_absent_valid_and_unknown_zones(self) -> None:
        raw = example()
        raw.pop("time_zone", None)
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertIsNone(config["time_zone"])
        for zone in ("Europe/Berlin", "America/New_York", "UTC", None):
            raw["time_zone"] = zone
            config, errors = check_config(raw)
            self.assertEqual(errors, [], zone)
            self.assertEqual(config["time_zone"], zone)
        for zone in ("Mars/Olympus", "europe/berlin", "", 1, ["UTC"]):
            raw["time_zone"] = zone
            _, errors = check_config(raw)
            self.assertTrue(any(error.startswith("time_zone ") for error in errors), (zone, errors))

    def test_monitor_mode_has_no_time_zone(self) -> None:
        raw = yaml.safe_load(MONITOR.read_text())
        raw["time_zone"] = "UTC"
        _, errors = check_config(raw)
        self.assertIn("time_zone is not a known field", errors)


class HeterogeneousClusterTest(unittest.TestCase):
    """Valid heterogeneous setups: CPU-only nodes, admin-defined partitions, separate storage machines."""

    def test_example_has_no_errors(self) -> None:
        _, errors = check_config(example())
        self.assertEqual(errors, [])

    def test_cpu_only_node_has_no_gpus(self) -> None:
        config, errors = check_config(example())
        self.assertEqual(errors, [])
        self.assertIsNone(config["machines"]["cpu1"]["gpu"])

    def test_home_on_storage_machine(self) -> None:
        raw = example()
        raw["machines"]["front"]["roles"] = ["front"]
        raw["machines"]["front"]["home_mount"] = "shared"
        del raw["machines"]["front"]["home"]
        raw["machines"]["store"] = {"address": "192.168.104.20", "roles": ["home"]}
        del raw["backup"]
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["machines"]["store"]["home"], {"device": None})
        self.assertIsNone(config["backup"])

    def test_shared_datasets_use_a_separate_storage_machine_and_disk(self) -> None:
        raw = example()
        raw["machines"]["store"]["roles"].append("shared")
        raw["machines"]["store"]["shared"] = {"device": "/dev/vdc"}
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["machines"]["store"]["shared"]["device"], "/dev/vdc")

        raw["machines"]["front"]["roles"].append("shared")
        raw["machines"]["front"]["shared"] = {"device": "/dev/vdc"}
        _, errors = check_config(raw)
        self.assertTrue(any("front" in error and "shared" in error for error in errors))

        raw["machines"]["front"]["roles"] = ["front"]
        del raw["machines"]["front"]["shared"]
        del raw["machines"]["front"]["home"]
        raw["machines"]["store"]["roles"] = ["home", "shared"]
        raw["machines"]["store"]["home"] = {"device": "/dev/vdc"}
        raw["machines"]["store"]["shared"] = {"device": "/dev/vdd"}
        del raw["machines"]["store"]["backup"]
        del raw["backup"]
        _, errors = check_config(raw)
        self.assertTrue(
            any("machines.store" in error and "must differ from the home server" in error for error in errors)
        )

    def test_admin_defined_partitions(self) -> None:
        raw = example()
        raw["partitions"] = {"gpu": {"default": True, "max_time": "2-00:00:00"}, "debug": {"max_time": "00:30:00"}}
        for name in ("gpu4", "gpu2", "gpu4i"):
            raw["machines"][name]["partitions"] = ["gpu"]
        raw["machines"]["cpu1"]["partitions"] = ["debug"]
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["partitions"]["debug"]["max_gpus_per_user"], "unlimited")

    def test_backup_to_outside_ssh_server(self) -> None:
        raw = example()
        del raw["machines"]["store"]
        raw["backup"]["to"] = "lab@storage.university.example:/backups/cluster"
        _, errors = check_config(raw)
        self.assertEqual(errors, [])

    def test_partition_job_types(self) -> None:
        config, errors = check_config(example())
        self.assertEqual(errors, [])
        self.assertEqual(config["partitions"]["main"]["jobs"], "batch")
        self.assertEqual(config["partitions"]["interactive"]["jobs"], "interactive")
        errors = mutate(lambda raw: raw["partitions"]["main"].update(jobs="gpu"))
        self.assertIn("partitions.main.jobs must be batch, interactive, or any", errors)
        errors = mutate(lambda raw: raw["partitions"].update(normal={"max_time": "01:00:00"}))
        self.assertIn("partitions.normal: the name normal is reserved by Slurm", errors)

    def test_minimal_gets_defaults(self) -> None:
        config, errors = check_config(yaml.safe_load(MINIMAL.read_text()))
        self.assertEqual(errors, [])
        self.assertEqual(config["policy"]["fairshare_weight"], 40000)
        self.assertEqual(config["policy"]["max_gpus_per_user"], "unlimited")
        self.assertEqual(config["home"], {"quota_soft_gb": 300, "quota_hard_gb": 400})
        self.assertEqual(config["scratch"], {"cleanup_days": 14, "job_retention_days": 7})
        self.assertIsNone(config["backup"])
        self.assertEqual(config["alerts"], {"slack": False, "backup_old_days": 7, "slow_home_mb_per_second": 50})

        self.assertEqual(
            config["auto_deploy"],
            {"enabled": False, "repository": None, "branch": "main", "every_minutes": 10, "webhook": False},
        )
        self.assertEqual(config["cluster"]["website"]["login_address"], "cluster.mylab.example.org")
        website = config["cluster"]["website"]
        self.assertEqual(website["path"], "/cluster/")
        self.assertEqual(website["allow"], [])
        self.assertIsNone(website["forwarded_by"])
        self.assertEqual(website["build"], "package")
        self.assertEqual(config["machines"]["gpu1"]["aliases"], [])
        self.assertEqual(config["partitions"]["main"]["jobs"], "any")

    def test_old_quota_grace_is_accepted_but_no_longer_applied(self) -> None:
        """Existing cluster files can retain the old setting during an upgrade."""
        raw = example()
        raw["home"]["quota_grace"] = "7days"
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertNotIn("quota_grace", config["home"])

    def test_job_retention_days_must_be_positive(self) -> None:
        """A bad cleanup cutoff is rejected before any deploy can run."""
        raw = example()
        raw["scratch"]["job_retention_days"] = 0
        _, errors = check_config(raw)
        self.assertIn("scratch.job_retention_days must be a positive integer", errors)


def mutate(change: Callable[[dict[str, Any]], None]) -> list[str]:
    """Apply one change to the example and return the validation errors."""
    raw = example()
    change(raw)
    return check_config(raw)[1]


class WebsiteFilesTest(unittest.TestCase):
    """Certificate, key, and logo paths are on the administrator's machine, relative to cluster.yml."""

    def write(self, folder: Path, website: dict[str, Any]) -> Path:
        raw = yaml.safe_load(EXAMPLE.read_text())
        raw["cluster"]["website"].update(website)
        path = folder / "cluster.yml"
        path.write_text(yaml.safe_dump(raw))
        return path

    def test_relative_paths_are_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "tls").mkdir()
            self.make_certificate(folder / "tls", "cert", "cluster.example.org", "90")
            (folder / "tls" / "cert.key").rename(folder / "tls" / "key.pem")
            (folder / "logo.png").write_text("x")
            website = {
                "https": "own",
                "certificate": "tls/cert.pem",
                "certificate_key": "tls/key.pem",
                "logo": "logo.png",
            }
            config, errors = load_config(self.write(folder, website), True, False)
            self.assertEqual(errors, [])
            resolved = config["cluster"]["website"]
            self.assertEqual(resolved["certificate"], str(folder.resolve() / "tls/cert.pem"))
            self.assertEqual(resolved["certificate_key"], str(folder.resolve() / "tls/key.pem"))
            self.assertEqual(resolved["logo"], str(folder.resolve() / "logo.png"))

    def make_certificate(self, folder: Path, name: str, hostname: str, days: str) -> None:
        """Write a self-signed certificate and key for `hostname` as <name>.pem and <name>.key."""
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", days, "-subj", f"/CN={hostname}",
             "-addext", f"subjectAltName=DNS:{hostname}", "-keyout", f"{name}.key", "-out", f"{name}.pem"],
            cwd=folder, capture_output=True, check=True,
        )  # fmt: skip

    def test_own_certificate_is_checked(self) -> None:
        """Before touching any machine: the certificate matches its key, names the hostname, and is not expired."""
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            self.make_certificate(folder, "good", "cluster.example.org", "90")
            self.make_certificate(folder, "other", "other.example.org", "90")
            good = {"https": "own", "certificate": "good.pem", "certificate_key": "good.key"}
            self.assertEqual(load_config(self.write(folder, good), True, False)[1], [])
            mismatched = {"https": "own", "certificate": "good.pem", "certificate_key": "other.key"}
            self.assertIn(
                "cluster.website.certificate_key does not match cluster.website.certificate",
                load_config(self.write(folder, mismatched), True, False)[1],
            )
            wrong_name = {"https": "own", "certificate": "other.pem", "certificate_key": "other.key"}
            self.assertIn(
                "cluster.website.certificate is not for cluster.example.org (it names other.example.org)",
                load_config(self.write(folder, wrong_name), True, False)[1],
            )
            (folder / "broken.pem").write_text("not a certificate")
            broken = {"https": "own", "certificate": "broken.pem", "certificate_key": "good.key"}
            self.assertIn(
                "cluster.website.certificate is not a PEM certificate",
                load_config(self.write(folder, broken), True, False)[1],
            )

    def test_automatic_deploy_keeps_the_front_nodes_certificate(self) -> None:
        """On the front node, the administrator's certificate files are not there: an automatic deploy keeps the
        certificate and key the last manual deploy installed."""
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            website = {
                "https": "own",
                "certificate": "/admin/laptop/cert.pem",
                "certificate_key": "/admin/laptop/key.pem",
            }
            config, errors = load_config(self.write(folder, website), True, True)
            self.assertEqual(errors, [])
            self.assertIsNone(config["cluster"]["website"]["certificate"])
            self.assertIsNone(config["cluster"]["website"]["certificate_key"])

    def test_missing_files_and_logo_types_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "logo.bmp").write_text("x")
            website = {"https": "own", "certificate": "cert.pem", "certificate_key": "/no/key.pem", "logo": "logo.bmp"}
            _, errors = load_config(self.write(folder, website), True, False)
            self.assertIn(f"cluster.website.certificate: {folder.resolve() / 'cert.pem'} not found", errors)
            self.assertIn("cluster.website.certificate_key: /no/key.pem not found", errors)
            self.assertIn("cluster.website.logo must be a .png, .svg, .jpg, or .webp file", errors)


class AutoDeployTest(unittest.TestCase):
    """Automatic deploys: the configuration repository, its branch, how often, the webhook, and the pinned version."""

    def test_defaults(self) -> None:
        config, errors = check_config(example())
        self.assertEqual(errors, [])
        self.assertEqual(
            config["auto_deploy"],
            {"enabled": False, "repository": None, "branch": "main", "every_minutes": 10, "webhook": False},
        )
        self.assertIsNone(config["nanohpc_version"])

    def test_enabled(self) -> None:
        raw = example()
        raw["nanohpc_version"] = "0.1.0"
        raw["auto_deploy"] = {
            "enabled": True,
            "repository": "git@github.com:lab/cluster-config.git",
            "branch": "stable",
            "every_minutes": 5,
        }
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["auto_deploy"]["branch"], "stable")
        self.assertEqual(config["nanohpc_version"], "0.1.0")

    def test_invalid(self) -> None:
        def enabled(raw: dict[str, Any]) -> None:
            raw["auto_deploy"] = {"enabled": True, "repository": "git@github.com:lab/c.git"}
            raw["nanohpc_version"] = "0.1.0"

        cases: list[tuple[Callable[[dict[str, Any]], None], str]] = [
            (lambda raw: raw["auto_deploy"].update(enabled=True, repository="git@github.com:lab/c.git"),
             "nanohpc_version is required when auto_deploy.enabled is true"),
            (lambda raw: (enabled(raw), raw["auto_deploy"].update(repository="https://github.com/lab/c.git")),
             "auto_deploy.repository must be a Git repository over SSH"),
            (lambda raw: (enabled(raw), raw["auto_deploy"].update(branch="main; rm")), "auto_deploy.branch must be a branch name"),
            (lambda raw: (enabled(raw), raw["auto_deploy"].update(repository="ssh://git@host.example.org:2222/lab/c.git")),
             "auto_deploy.repository must be a Git repository over SSH"),
            (lambda raw: (enabled(raw), raw["auto_deploy"].update(every_minutes=0)), "auto_deploy.every_minutes must be"),
            (lambda raw: (enabled(raw), raw.update(nanohpc_version="latest")), "nanohpc_version must be a version"),
            (lambda raw: raw["auto_deploy"].update(webhook=True), "auto_deploy.webhook needs auto_deploy.enabled"),
        ]  # fmt: skip
        for change, expected in cases:
            with self.subTest(expected):
                errors = mutate(change)
                self.assertTrue(any(expected in error for error in errors), f"expected {expected!r} in {errors}")

    def test_webhook_secret_from_env(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            raw = example()
            raw["nanohpc_version"] = "0.1.0"
            raw["auto_deploy"] = {"enabled": True, "repository": "git@github.com:lab/c.git", "webhook": True}
            path = folder / "cluster.yml"
            path.write_text(yaml.safe_dump(raw))
            _, errors = load_config(path, True, False)
            self.assertIn(
                f"auto_deploy.webhook is true but {folder.resolve() / '.env'} has no NANOHPC_DEPLOY_WEBHOOK_SECRET",
                errors,
            )
            (folder / ".env").write_text("NANOHPC_DEPLOY_WEBHOOK_SECRET=short\n")
            _, errors = load_config(path, True, False)
            self.assertIn(
                "NANOHPC_DEPLOY_WEBHOOK_SECRET in .env must be at least 32 characters (for example openssl rand -hex 32)",
                errors,
            )
            secret = "s" * 40
            (folder / ".env").write_text(f"NANOHPC_DEPLOY_WEBHOOK_SECRET={secret}\n")
            config, errors = load_config(path, True, False)
            self.assertEqual(errors, [])
            self.assertEqual(config["secrets"]["deploy_webhook"], secret)


class SecretsTest(unittest.TestCase):
    """Secrets are in a .env file next to cluster.yml (never committed), read only when they are needed."""

    def write(self, folder: Path, slack: bool, env: str | None) -> Path:
        raw = yaml.safe_load(EXAMPLE.read_text())
        raw["alerts"]["slack"] = slack
        path = folder / "cluster.yml"
        path.write_text(yaml.safe_dump(raw))
        if env is not None:
            (folder / ".env").write_text(env)
        return path

    def test_slack_webhook_from_env(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            env = "# alerts\nOTHER=1\nNANOHPC_SLACK_WEBHOOK='https://hooks.slack.com/services/T/B/x'\n"
            config, errors = load_config(self.write(folder, True, env), True, False)
            self.assertEqual(errors, [])
            self.assertEqual(
                config["secrets"],
                {
                    "slack_webhook": "https://hooks.slack.com/services/T/B/x",
                    "slack_bot_token": None,
                    "deploy_webhook": None,
                    "slack_app_token": None,
                    "anthropic_api_key": None,
                    "tailscale_auth_key": None,
                },
            )

    def test_missing_webhook_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            _, errors = load_config(self.write(folder, True, None), True, False)
            self.assertIn(f"alerts.slack is true but {folder.resolve() / '.env'} has no NANOHPC_SLACK_WEBHOOK", errors)
            _, errors = load_config(self.write(folder, True, "NANOHPC_SLACK_WEBHOOK=not a url\n"), True, False)
            self.assertIn("NANOHPC_SLACK_WEBHOOK in .env must be an http(s) URL", errors)

    def test_secrets_are_read_before_their_feature_is_on(self) -> None:
        """Secrets in .env reach the front node even when their feature is still off, so a later commit can turn
        Slack alerts or the webhook on in an automatic deploy."""
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            secret = "s" * 40
            env = f"NANOHPC_SLACK_WEBHOOK=https://hooks.slack.com/services/T/B/x\nNANOHPC_SLACK_BOT_TOKEN=xoxb-test\nNANOHPC_DEPLOY_WEBHOOK_SECRET={secret}\n"
            config, errors = load_config(self.write(folder, False, env), True, False)
            self.assertEqual(errors, [])
            self.assertEqual(
                config["secrets"],
                {
                    "slack_webhook": "https://hooks.slack.com/services/T/B/x",
                    "slack_bot_token": "xoxb-test",
                    "deploy_webhook": secret,
                    "slack_app_token": None,
                    "anthropic_api_key": None,
                    "tailscale_auth_key": None,
                },
            )

    def test_no_secrets_needed_without_slack(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config, errors = load_config(self.write(Path(directory), False, None), True, False)
            self.assertEqual(errors, [])
            self.assertEqual(
                config["secrets"],
                {
                    "slack_webhook": None,
                    "slack_bot_token": None,
                    "deploy_webhook": None,
                    "slack_app_token": None,
                    "anthropic_api_key": None,
                    "tailscale_auth_key": None,
                },
            )

    def test_slack_member_id_is_optional_and_validated(self) -> None:
        raw = example()
        raw["users"][0]["slack_id"] = "U123ABC"
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["users"][0]["slack_id"], "U123ABC")
        raw["users"][0]["slack_id"] = "not a Slack ID; --bad"
        _, errors = check_config(raw)
        self.assertTrue(any("users[0].slack_id" in error for error in errors))

    def test_bad_bot_token_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = self.write(folder, False, "NANOHPC_SLACK_BOT_TOKEN=invalid\n")
            _, errors = load_config(path, True, False)
            self.assertIn("NANOHPC_SLACK_BOT_TOKEN in .env must be a Slack bot token starting xoxb-", errors)

    def test_slack_member_id_requires_bot_token_when_alerts_are_on(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            raw = example()
            raw["alerts"]["slack"] = True
            raw["users"][0]["slack_id"] = "U123ABC"
            path = folder / "cluster.yml"
            path.write_text(yaml.safe_dump(raw))
            (folder / ".env").write_text("NANOHPC_SLACK_WEBHOOK=https://hooks.slack.com/services/T/B/x\n")
            _, errors = load_config(path, True, False)
            self.assertIn(
                f"users with slack_id need NANOHPC_SLACK_BOT_TOKEN in {folder.resolve() / '.env'} when alerts.slack is true",
                errors,
            )


class TestAccountConfigTest(unittest.TestCase):
    """Slurm users may be marked as test accounts without changing their login setup."""

    def test_test_account_is_optional_and_boolean(self) -> None:
        raw = example()
        raw["users"][0]["test_account"] = True
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertTrue(config["users"][0]["test_account"])
        self.assertNotIn("test_account", config["users"][1])

        raw["users"][0]["test_account"] = "yes"
        _, errors = check_config(raw)
        self.assertIn("users[0].test_account must be true or false", errors)


class InvalidConfigTest(unittest.TestCase):
    """Each wrong configuration is rejected with a message naming the field."""

    def assert_rejected(self, change: Callable[[dict[str, Any]], None], expected: str) -> None:
        errors = mutate(change)
        self.assertTrue(any(expected in error for error in errors), f"expected {expected!r} in {errors}")

    def test_cases(self) -> None:
        machines = lambda raw: raw["machines"]
        cases: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
            ("not a mapping", lambda raw: raw.update(machines=[]), "machines must be a mapping"),
            ("unknown top-level key", lambda raw: raw.update(polcy={}), "polcy is not a known field"),
            (
                "unknown machine key",
                lambda raw: machines(raw)["gpu4"].update(memroy_mb=1),
                "machines.gpu4.memroy_mb is not a known field",
            ),
            (
                "missing cpu part",
                lambda raw: machines(raw)["gpu4"]["cpu"].pop("sockets"),
                "machines.gpu4.cpu.sockets is required",
            ),
            (
                "zero memory",
                lambda raw: machines(raw)["gpu4"].update(memory_mb=0),
                "machines.gpu4.memory_mb must be a positive integer",
            ),
            (
                "boolean count",
                lambda raw: machines(raw)["gpu4"]["gpu"].update(count=True),
                "machines.gpu4.gpu.count must be a positive integer",
            ),
            (
                "missing gpu type",
                lambda raw: machines(raw)["gpu4"]["gpu"].pop("type"),
                "machines.gpu4.gpu.type is required",
            ),
            (
                "bad gpu type",
                lambda raw: machines(raw)["gpu4"]["gpu"].update(type="RTX 4090"),
                "machines.gpu4.gpu.type must be",
            ),
            (
                "bad machine name",
                lambda raw: machines(raw).update({"9node": machines(raw).pop("gpu2")}),
                "machines.9node: the name must",
            ),
            (
                "not ipv4",
                lambda raw: machines(raw)["gpu4"].update(address="gpu4.lab"),
                "machines.gpu4.address must be an IPv4 address",
            ),
            (
                "duplicate address",
                lambda raw: machines(raw)["gpu2"].update(address="192.168.104.11"),
                "machines.gpu2.address 192.168.104.11 is already used by machines.gpu4",
            ),
            (
                "duplicate alias",
                lambda raw: machines(raw)["gpu2"].update(aliases=["gpu4"]),
                "machines.gpu2.aliases: gpu4 is already used by machines.gpu4",
            ),
            (
                "unknown role",
                lambda raw: machines(raw)["gpu4"].update(roles=["worker"]),
                "machines.gpu4.roles: unknown role worker",
            ),
            (
                "no roles",
                lambda raw: machines(raw)["gpu4"].update(roles=[]),
                "machines.gpu4.roles must be a non-empty list",
            ),
            (
                "two front",
                lambda raw: machines(raw)["store"].update(roles=["front"]),
                "exactly one machine must have the front role, found 2",
            ),
            (
                "no home",
                lambda raw: machines(raw)["front"].update(roles=["front"]),
                "exactly one machine must have the home role, found 0",
            ),
            (
                "no compute",
                lambda raw: [machines(raw).pop(n) for n in ("gpu4", "gpu2", "cpu1", "gpu4i")],
                "at least one machine must have the compute role",
            ),
            (
                "front runs jobs",
                lambda raw: machines(raw)["front"].update(roles=["front", "home", "compute"]),
                "machines.front: the front role cannot be combined with compute",
            ),
            (
                "backup on home",
                lambda raw: machines(raw)["front"].update(roles=["front", "home", "backup"]),
                "machines.front: the backup role cannot be on the home machine",
            ),
            (
                "compute field on storage",
                lambda raw: machines(raw)["store"].update(memory_mb=4096),
                "machines.store.memory_mb is only for compute machines",
            ),
            (
                "home field without role",
                lambda raw: machines(raw)["gpu4"].update(home={"device": "/dev/vdb"}),
                "machines.gpu4.home is only for the home machine",
            ),
            (
                "home device not a device",
                lambda raw: machines(raw)["front"]["home"].update(device="/data"),
                "machines.front.home.device must be a device path under /dev/",
            ),
            (
                "backup path relative",
                lambda raw: machines(raw)["store"]["backup"].update(path="backup"),
                "machines.store.backup.path must be an absolute path",
            ),
            (
                "scratch both kinds",
                lambda raw: machines(raw)["gpu4"]["scratch"].update(image_gb=10),
                "machines.gpu4.scratch must have exactly one of device or image_gb",
            ),
            ("scratch missing", lambda raw: machines(raw)["gpu4"].pop("scratch"), "machines.gpu4.scratch is required"),
            (
                "scratch device",
                lambda raw: machines(raw)["gpu4"].update(scratch={"device": "/scratch"}),
                "machines.gpu4.scratch.device must be a device path under /dev/",
            ),
            (
                "unknown partition",
                lambda raw: machines(raw)["gpu4"].update(partitions=["batch"]),
                "machines.gpu4.partitions: unknown partition batch",
            ),
            (
                "duplicate partition",
                lambda raw: machines(raw)["gpu4"].update(partitions=["main", "main"]),
                "machines.gpu4.partitions has duplicates",
            ),
            (
                "empty partition",
                lambda raw: raw["partitions"].update(debug={"max_time": "01:00:00"}),
                "partitions.debug has no compute machines",
            ),
            (
                "two defaults",
                lambda raw: raw["partitions"]["interactive"].update(default=True),
                "exactly one partition must have default: true, found 2",
            ),
            (
                "bad max_time",
                lambda raw: raw["partitions"]["main"].update(max_time="24h"),
                "partitions.main.max_time must be a Slurm time",
            ),
            (
                "bad partition name",
                lambda raw: raw["partitions"].update({"Main Queue": {"max_time": "01:00:00"}}),
                "partitions.Main Queue: the name must",
            ),
            (
                "bad gpu limit",
                lambda raw: raw["partitions"]["interactive"].update(max_gpus_per_user=0),
                "partitions.interactive.max_gpus_per_user must be a positive integer or unlimited",
            ),
            (
                "admin not user",
                lambda raw: raw["cluster"].update(admins=["carol"]),
                "cluster.admins: carol is not in users",
            ),
            ("bad cluster name", lambda raw: raw["cluster"].update(name="Lab Cluster"), "cluster.name must"),
            (
                "own https without cert",
                lambda raw: raw["cluster"]["website"].update(https="own"),
                "cluster.website.certificate is required when https is own",
            ),
            (
                "plain http",
                lambda raw: raw["cluster"]["website"].update(https="none"),
                "cluster.website.https must be letsencrypt or own",
            ),
            (
                "duplicate uid",
                lambda raw: raw["users"][1].update(uid=2000),
                "users[1].uid 2000 is already used by alice",
            ),
            ("duplicate user", lambda raw: raw["users"][1].update(name="alice"), "users[1].name alice is already used"),
            ("system uid", lambda raw: raw["users"][0].update(uid=999), "users[0].uid must be at least 1000"),
            (
                "no ssh keys",
                lambda raw: raw["users"][0].update(ssh_keys=[]),
                "users[0].ssh_keys must be a non-empty list",
            ),
            ("bad user name", lambda raw: raw["users"][0].update(name="Alice"), "users[0].name must"),
            (
                "bad policy value",
                lambda raw: raw["policy"].update(default_cpus_per_gpu="four"),
                "policy.default_cpus_per_gpu must be a positive integer",
            ),
            (
                "bad half life",
                lambda raw: raw["policy"].update(fairshare_half_life="7 days"),
                "policy.fairshare_half_life must be a Slurm time",
            ),
            (
                "quota order",
                lambda raw: raw["home"].update(quota_soft_gb=500),
                "home.quota_soft_gb must not be larger than home.quota_hard_gb",
            ),
            (
                "backup unknown machine",
                lambda raw: raw["backup"].update(to="nas"),
                "backup.to must be a machine with the backup role or user@host:/path",
            ),
            (
                "backup to non-backup machine",
                lambda raw: raw["backup"].update(to="gpu4"),
                "backup.to must be a machine with the backup role or user@host:/path",
            ),
            (
                "backup machine unused",
                lambda raw: raw.pop("backup"),
                "machines.store has the backup role but backup.to does not use it",
            ),
            ("bad backup time", lambda raw: raw["backup"].update(time="3am"), "backup.time must be HH:MM"),
            (
                "auto deploy without repo",
                lambda raw: raw["auto_deploy"].update(enabled=True),
                "auto_deploy.repository is required when auto_deploy.enabled is true",
            ),
            ("slack not bool", lambda raw: raw["alerts"].update(slack="yes"), "alerts.slack must be true or false"),
            (
                "backup days not positive",
                lambda raw: raw["alerts"].update(backup_old_days=0),
                "alerts.backup_old_days must be a positive integer",
            ),
            (
                "slow home not positive",
                lambda raw: raw["alerts"].update(slow_home_mb_per_second="fast"),
                "alerts.slow_home_mb_per_second must be a positive integer",
            ),
        ]
        for label, change, expected in cases:
            with self.subTest(label):
                self.assert_rejected(change, expected)


class RobustInputTest(unittest.TestCase):
    """Odd files and odd values give a message naming the problem, never a crash or a silent pass."""

    def run_text(self, text: str) -> subprocess.CompletedProcess[str]:
        """Write `text` to a temporary cluster.yml and validate it with the command."""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cluster.yml"
            path.write_text(text)
            return run_validate(path)

    def test_missing_file(self) -> None:
        result = run_validate(ROOT / "no-such-cluster.yml")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no-such-cluster.yml: file not found", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_empty_file_names_the_sections(self) -> None:
        for text in ("", "null\n", "- a\n"):
            with self.subTest(text=text):
                result = self.run_text(text)
                self.assertEqual(result.returncode, 1)
                self.assertIn(
                    "the file must be a mapping with the sections cluster, machines, users, partitions", result.stderr
                )

    def test_duplicate_keys_are_rejected(self) -> None:
        text = EXAMPLE.read_text().replace(
            "  main:\n    default: true", "  main:\n    max_time: '01:00:00'\n  main:\n    default: true"
        )
        result = self.run_text(text)
        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate key main", result.stderr)

    def test_wrong_types_do_not_crash(self) -> None:
        cases: list[tuple[Callable[[dict[str, Any]], None], str]] = [
            (lambda raw: raw["cluster"].update(admins=[["alice"]]), "cluster.admins[0] must be a user name"),
            (lambda raw: raw["users"][0].update(name=["a"]), "users[0].name must"),
            (
                lambda raw: raw["machines"]["gpu4"].update(partitions=[["main"]]),
                "machines.gpu4.partitions[0] must be a partition name",
            ),
            (
                lambda raw: raw["machines"]["gpu4"].update(aliases=[5]),
                "machines.gpu4.aliases must be a list of strings",
            ),
        ]
        for change, expected in cases:
            with self.subTest(expected):
                errors = mutate(change)
                self.assertTrue(any(expected in error for error in errors), f"expected {expected!r} in {errors}")

    def test_unsafe_values_are_rejected(self) -> None:
        machines = lambda raw: raw["machines"]
        cases: list[tuple[Callable[[dict[str, Any]], None], str]] = [
            (
                lambda raw: raw["users"][0].update(ssh_keys=["garbage"]),
                "users[0].ssh_keys[0] must be one public key line",
            ),
            (
                lambda raw: raw["users"][0].update(ssh_keys=["ssh-ed25519 AAAA a\nssh-rsa BBBB b"]),
                "users[0].ssh_keys[0] must be one public key line",
            ),
            (lambda raw: raw["users"][0].update(name="root"), "users[0].name root is a system account"),
            (lambda raw: raw["users"][0].update(uid=65534), "users[0].uid must be at most 60000"),
            (
                lambda raw: machines(raw).update(GPU4=machines(raw).pop("gpu2")),
                "machines.GPU4.aliases: GPU4 is already used by machines.gpu4",
            ),
            (
                lambda raw: machines(raw).update(localhost=machines(raw).pop("gpu2")),
                "machines.localhost.aliases: localhost is reserved",
            ),
            (
                lambda raw: machines(raw)["gpu4"].update(address="127.0.0.1"),
                "machines.gpu4.address must be the machine's network address",
            ),
            (
                lambda raw: machines(raw)["gpu4"].update(address="0.0.0.0"),
                "machines.gpu4.address must be the machine's network address",
            ),
            (
                lambda raw: machines(raw)["store"]["backup"].update(path="/"),
                "machines.store.backup.path must be an absolute path",
            ),
            (
                lambda raw: machines(raw)["store"]["backup"].update(path="/srv/../etc"),
                "machines.store.backup.path must be an absolute path",
            ),
            (
                lambda raw: raw["partitions"]["main"].update(max_time="99:99:99"),
                "partitions.main.max_time must be a Slurm time",
            ),
            (lambda raw: raw["partitions"]["main"].update(max_time=86400), 'in quotes, like "24:00:00"'),
            (
                lambda raw: raw["cluster"]["website"].update(https="own", certificate="", certificate_key="k.pem"),
                "cluster.website.certificate is required when https is own",
            ),
            (
                lambda raw: raw["cluster"]["website"].update(certificate="/c.pem"),
                "cluster.website.certificate is only used when https is own",
            ),
            (lambda raw: raw["cluster"]["website"].update(logo=5), "cluster.website.logo must be a file path"),
            (
                lambda raw: raw["cluster"]["website"].update(login_address=5),
                "cluster.website.login_address must be a host name",
            ),
            (
                lambda raw: raw["backup"].update(to="lab@backup.example.org:/"),
                "backup.to must be a machine with the backup role or user@host:/path",
            ),
            (
                lambda raw: raw["backup"].update(to="lab@backup.example.org:/srv/../etc"),
                "backup.to must be a machine with the backup role or user@host:/path",
            ),
            (lambda raw: raw["backup"].update(exclude=["$HOME/x"]), "backup.exclude[0] must be a plain rsync pattern"),
            (lambda raw: raw["backup"].update(exclude=["50%"]), "backup.exclude[0] must be a plain rsync pattern"),
            (
                lambda raw: raw["users"].append(
                    {"name": "nanohpc-backup", "uid": 2050, "ssh_keys": raw["users"][0]["ssh_keys"]}
                ),
                "users[2].name nanohpc-backup is reserved for nanoHPC",
            ),
            (lambda raw: raw["cluster"]["website"].update(path="cluster"), "cluster.website.path must be a URL path"),
            (lambda raw: raw["cluster"]["website"].update(path="/a b/"), "cluster.website.path must be a URL path"),
            (lambda raw: raw["cluster"]["website"].update(path="/x/../"), "cluster.website.path must be a URL path"),
            (lambda raw: raw["cluster"]["website"].update(allow="10.0.0.0/8"), "cluster.website.allow must be a list"),
            (
                lambda raw: raw["cluster"]["website"].update(allow=["10.0.0.0/33"]),
                "cluster.website.allow[0] must be a network",
            ),
            (
                lambda raw: raw["cluster"]["website"].update(forwarded_by="lab server"),
                "cluster.website.forwarded_by must be an IP address",
            ),
            (
                lambda raw: raw["cluster"]["website"].update(build="docker"),
                "cluster.website.build must be package or front",
            ),
        ]
        for change, expected in cases:
            with self.subTest(expected):
                errors = mutate(change)
                self.assertTrue(any(expected in error for error in errors), f"expected {expected!r} in {errors}")

    def test_valid_variants_are_accepted(self) -> None:
        cases: list[Callable[[dict[str, Any]], None]] = [
            lambda raw: raw["machines"]["gpu4"]["gpu"].update(type="a100-80gb"),
            lambda raw: raw["machines"]["front"].update(home=None),
            lambda raw: raw["cluster"]["website"].update(
                https="own", certificate="/etc/ssl/c.pem", certificate_key="/etc/ssl/k.pem"
            ),
            lambda raw: raw["partitions"]["main"].update(max_time="7-12:00:00"),
            lambda raw: raw["cluster"]["website"].update(path="/"),
            lambda raw: raw["cluster"]["website"].update(path="/lab/cluster"),
            lambda raw: raw["cluster"]["website"].update(
                allow=["10.0.0.0/8", "192.168.1.7", "2001:db8::/32"], forwarded_by="203.0.113.5", build="front"
            ),
        ]
        for index, change in enumerate(cases):
            with self.subTest(index):
                self.assertEqual(mutate(change), [])

    def test_website_hostname_and_login_address(self) -> None:
        """The hostname is used lowercase (as certificates store it); a null login address means the hostname."""
        raw = example()
        raw["cluster"]["website"].update(hostname="Cluster.Example.ORG", login_address=None)
        config, errors = check_config(raw)
        self.assertEqual(errors, [])
        self.assertEqual(config["cluster"]["website"]["hostname"], "cluster.example.org")
        self.assertEqual(config["cluster"]["website"]["login_address"], "cluster.example.org")
        raw = example()
        raw["cluster"]["website"].update(hostname="my_cluster.example.org")
        _, errors = check_config(raw)
        self.assertIn("cluster.website.hostname must be a DNS name (letters, digits, - and .)", errors[0])

    def test_storage_roles_do_not_run_jobs(self) -> None:
        def home_on_compute(raw: dict[str, Any]) -> None:
            raw["machines"]["front"]["roles"] = ["front"]
            del raw["machines"]["front"]["home"]
            raw["machines"]["gpu4"]["roles"] = ["compute", "home"]

        def backup_on_compute(raw: dict[str, Any]) -> None:
            del raw["machines"]["store"]
            raw["machines"]["gpu4"]["roles"] = ["compute", "backup"]
            raw["machines"]["gpu4"]["backup"] = {"path": "/srv/backup"}
            raw["backup"]["to"] = "gpu4"

        for change, expected in [
            (home_on_compute, "machines.gpu4: the home role cannot be combined with compute"),
            (backup_on_compute, "machines.gpu4: the backup role cannot be combined with compute"),
        ]:
            with self.subTest(expected):
                errors = mutate(change)
                self.assertTrue(any(expected in error for error in errors), f"expected {expected!r} in {errors}")

    def test_limits_no_machine_can_meet_are_rejected(self) -> None:
        # The example has 10 GPUs: gpu4 (4, main+interactive), gpu2 (2, main), gpu4i (4, interactive).
        # Compute machines have 4096 MB; GPU machines have 8 CPUs.
        cases: list[tuple[Callable[[dict[str, Any]], None], str]] = [
            (
                lambda raw: raw["partitions"]["interactive"].update(max_gpus_per_user=9),
                "partitions.interactive.max_gpus_per_user 9 is more than the 8 GPUs in the partition",
            ),
            (
                lambda raw: raw["policy"].update(max_gpus_per_user=11),
                "policy.max_gpus_per_user 11 is more than the 10 GPUs in the cluster",
            ),
            (
                lambda raw: raw["policy"].update(default_memory_mb_per_cpu=5000),
                "policy.default_memory_mb_per_cpu 5000 is more than the memory of any compute machine (4096)",
            ),
            (
                lambda raw: raw["policy"].update(default_cpus_per_gpu=9),
                "policy.default_cpus_per_gpu 9 is more than the CPUs of any GPU machine (8)",
            ),
        ]
        for change, expected in cases:
            with self.subTest(expected):
                errors = mutate(change)
                self.assertTrue(any(expected in error for error in errors), f"expected {expected!r} in {errors}")
        limits_at_capacity = mutate(
            lambda raw: (
                raw["partitions"]["interactive"].update(max_gpus_per_user=8),
                raw["policy"].update(max_gpus_per_user=10, default_memory_mb_per_cpu=4096, default_cpus_per_gpu=8),
            )
        )
        self.assertEqual(limits_at_capacity, [])

    def test_bad_roles_give_one_error(self) -> None:
        errors = mutate(lambda raw: raw["machines"]["gpu4"].update(roles="compute"))
        self.assertIn("machines.gpu4.roles must be a non-empty list", errors)
        self.assertFalse(any("is only for compute machines" in error for error in errors), errors)


if __name__ == "__main__":
    unittest.main()

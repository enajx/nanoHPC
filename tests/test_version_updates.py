"""The weekly release check (scripts/version_updates.py): which releases are taken, and the pins it changes.

The release lists here are written by hand (no network); the check against the real release pages runs in the
weekly GitHub workflow (.github/workflows/version-updates.yml).
"""

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

from nanohpc import deploy

ROOT = Path(__file__).resolve().parents[1]


def load_script() -> Any:
    """Import scripts/version_updates.py as a module; its main program does not run."""
    spec = importlib.util.spec_from_file_location("version_updates", ROOT / "scripts/version_updates.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = load_script()


class ChooseTest(unittest.TestCase):
    def test_grafana_stays_in_its_minor_line_and_takes_security_releases(self) -> None:
        releases = ["13.2.7", "13.2.8", "13.2.8+security-01", "13.3.2", "14.0.0", "13.2.9-beta1"]
        self.assertEqual(script.choose("13.2.7", releases, "minor"), ("13.2.8+security-01", "14.0.0"))

    def test_major_line_takes_new_minor_releases(self) -> None:
        releases = ["3.15.0", "3.15.1", "3.16.0", "4.0.0", "3.17.0-rc.0"]
        self.assertEqual(script.choose("3.15.0", releases, "major"), ("3.16.0", "4.0.0"))
        self.assertEqual(script.choose("24.21.0", ["24.20.0", "24.21.0"], "major"), (None, None))


class PinTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="version-updates-"))
        self.addCleanup(shutil.rmtree, self.repo)
        (self.repo / "src/nanohpc").mkdir(parents=True)
        shutil.copy(ROOT / script.DEPLOY, self.repo / script.DEPLOY)
        (self.repo / "tests").mkdir()

    def program(self, name: str) -> Any:
        return next(program for program in script.PROGRAMS if program.name == name)

    def test_every_pin_is_found(self) -> None:
        for program in script.PROGRAMS:
            with self.subTest(program.name):
                version, _ = script.read_pin(self.repo, program)
                self.assertIsNotNone(script.parse(version))
        self.assertEqual(
            script.read_pin(self.repo, self.program("Grafana")),
            (deploy.METRICS["grafana"]["version"], deploy.METRICS["grafana"]["sha256"]),
        )
        self.assertEqual(script.read_pin(self.repo, self.program("certbot")), (deploy.CERTBOT["version"], {}))

    def test_apply_changes_that_pin_and_its_test_lines_only(self) -> None:
        old = deploy.METRICS["grafana"]["version"]
        node_exporter = deploy.METRICS["node_exporter"]
        test = self.repo / "tests/test_example.py"
        test.write_text(f'grafana = "{old}"\nother = "{old}"\n')
        script.apply(self.repo, self.program("Grafana"), "13.9.9", {"amd64": "a" * 64, "arm64": "b" * 64})
        self.assertEqual(
            script.read_pin(self.repo, self.program("Grafana")), ("13.9.9", {"amd64": "a" * 64, "arm64": "b" * 64})
        )
        self.assertEqual(
            script.read_pin(self.repo, self.program("node_exporter")),
            (node_exporter["version"], node_exporter["sha256"]),
        )
        self.assertEqual(test.read_text(), f'grafana = "13.9.9"\nother = "{old}"\n')


if __name__ == "__main__":
    unittest.main()

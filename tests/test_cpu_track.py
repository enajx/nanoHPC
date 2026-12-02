"""The CPU track: jobs without a GPU go to the machines without GPUs first, then to a capped share of the GPU machines.

Runs the rendered job_submit.lua with the lua interpreter and a small stand-in for Slurm's Lua table (no Slurm).
"""

import copy
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from nanohpc.config import check_config
from nanohpc.render import render

ROOT = Path(__file__).resolve().parents[1]


def config_of(change: Callable[[dict[str, Any]], None] | None) -> dict[str, Any]:
    """Return the validated example cluster (cpu1 without GPUs; gpu2 shares 4 CPUs and 1024 MiB per CPU)."""
    raw = copy.deepcopy(yaml.safe_load((ROOT / "examples/cluster.yml").read_text()))
    if change is not None:
        change(raw)
    config, errors = check_config(raw)
    assert errors == [], errors
    return config


def run(request: str, record: str | None, uid: int, config: dict[str, Any]) -> tuple[int, str, str, str, str]:
    """Submit (or, with a record, modify) one job; return the code, the message, and the job's partition,
    excluded and named machines afterwards."""
    lua = render(config, {name: name for name in config["machines"]}, False).job_submit_lua
    hook, _ = lua.rsplit("return slurm.SUCCESS", 1)
    prelude = """
local message = ""
slurm = {
    SUCCESS = 0, ERROR = 1, NO_VAL = 4294967294, NO_VAL16 = 65534, jobs = {},
    log_user = function(format, ...) message = string.format(format, ...) end,
}
"""
    call = (
        f"local job = {request}\nlocal code = slurm_job_submit(job, {{}}, {uid})\n"
        if record is None
        else f"local job = {request}\nlocal code = slurm_job_modify(job, {record}, {{}}, {uid})\n"
    )
    result_line = (
        'io.write(code .. "|" .. message .. "|" .. tostring(job.partition) .. "|" .. tostring(job.exc_nodes)'
        ' .. "|" .. tostring(job.req_nodes))\n'
    )
    with tempfile.TemporaryDirectory() as folder:
        script = Path(folder) / "test.lua"
        script.write_text(prelude + hook + call + result_line)
        result = subprocess.run(["lua", str(script)], text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    code, message, partition, excluded, named = result.stdout.split("|")
    return int(code), message, partition, excluded, named


BATCH = 'user_id=1000, script="#!/bin/bash", time_limit=60'


class SlurmConfTest(unittest.TestCase):
    """slurm.conf has the CPU track's partitions, from the default partition's machines."""

    def test_partitions(self) -> None:
        config = config_of(None)
        conf = render(config, {name: name for name in config["machines"]}, False).slurm_conf
        self.assertIn(
            "PartitionName=cpu Nodes=cpu1 Default=NO MaxTime=24:00:00 DefMemPerCPU=1024 QoS=cpu AllowQos=normal "
            "PriorityTier=2 ",
            conf,
        )
        # gpu4 is also in the interactive partition, so it stays free for shells.
        self.assertIn(
            "PartitionName=cpu-on-gpu Nodes=gpu2 Default=NO MaxTime=24:00:00 DefMemPerCPU=1024 MaxCPUsPerNode=4 "
            "MaxMemPerCPU=1024 QoS=cpu-on-gpu ",
            conf,
        )
        config = config_of(lambda raw: raw["policy"].update(cpu_job_gpu_machine_max_cpus=0))
        conf = render(config, {name: name for name in config["machines"]}, False).slurm_conf
        self.assertNotIn("cpu-on-gpu", conf)

    def test_fair_share_counts_cpu_time(self) -> None:
        """Jobs without a GPU count 32 CPU-hours as 1 GPU-hour by default; GPU partitions count only GPUs."""
        config = config_of(None)
        conf = render(config, {name: name for name in config["machines"]}, False).slurm_conf
        lines = {line.split()[0]: line for line in conf.splitlines() if line.startswith("PartitionName=")}
        for name in ("PartitionName=cpu", "PartitionName=cpu-on-gpu"):
            self.assertIn(" TRESBillingWeights=CPU=0.03125,Mem=0,GRES/gpu=1 ", lines[name])
        for name in ("PartitionName=main", "PartitionName=interactive"):
            self.assertIn(" TRESBillingWeights=CPU=0,Mem=0,GRES/gpu=1 ", lines[name])
        self.assertIn("PriorityDecayHalfLife=180-00:00:00\n", conf)
        config = config_of(lambda raw: raw["policy"].update(cpu_billing_weight=0.0625))
        conf = render(config, {name: name for name in config["machines"]}, False).slurm_conf
        self.assertIn("PartitionName=cpu Nodes=cpu1 ", conf)
        self.assertEqual(conf.count("TRESBillingWeights=CPU=0.0625,"), 2)

    def test_reserved_names(self) -> None:
        raw = copy.deepcopy(yaml.safe_load((ROOT / "examples/cluster.yml").read_text()))
        raw["partitions"]["cpu"] = {"max_time": "01:00:00"}
        self.assertIn(
            "partitions.cpu: the name cpu is reserved by nanoHPC for jobs without a GPU", check_config(raw)[1]
        )


class RoutingTest(unittest.TestCase):
    """job_submit.lua moves jobs without a GPU into the CPU track."""

    def test_jobs_without_a_gpu_try_the_cpu_machines_first(self) -> None:
        config = config_of(None)
        for partition in ["", 'partition="main", ', 'partition="cpu", ', 'partition="cpu-on-gpu", ']:
            with self.subTest(partition=partition or "default"):
                self.assertEqual(run(f"{{{partition}{BATCH}}}", None, 1000, config)[:3], (0, "", "cpu,cpu-on-gpu"))
        # A GPU job stays where it was sent; a GPU job sent to the CPU track is refused.
        self.assertEqual(run(f'{{{BATCH}, tres_per_job="gres/gpu:1"}}', None, 1000, config)[:3], (0, "", "nil"))
        code, message, *_ = run(f'{{partition="cpu", {BATCH}, tres_per_job="gres/gpu:1"}}', None, 1000, config)
        self.assertEqual((code, "cpu is for jobs without a GPU" in message), (1, True))
        # Shells and other partitions are left alone.
        shell = '{user_id=1000, partition="interactive", argc=2, argv={[0]="bash", [1]="-l"}, time_limit=60}'
        self.assertEqual(run(shell, None, 1000, config)[:3], (0, "", "interactive"))

    def test_jobs_above_the_gpu_machines_share_run_only_on_cpu_machines(self) -> None:
        config = config_of(None)
        for request in ["cpus_per_task=2, min_mem_per_node=4096", "min_mem_per_cpu=2048", "shared=0"]:
            with self.subTest(request=request):
                self.assertEqual(run(f"{{{BATCH}, {request}}}", None, 1000, config)[:3], (0, "", "cpu"))
        # Too large for every machine without GPUs: refused, so it cannot reach the GPU machines either.
        for request in ["cpus_per_task=5", "min_mem_per_node=8192"]:
            with self.subTest(request=request):
                code, message, *_ = run(f"{{{BATCH}, {request}}}", None, 1000, config)
                self.assertEqual(code, 1)
                self.assertIn("must fit on one machine without GPUs: at most 4 CPUs and 4 GiB", message)

    def test_without_cpu_machines_jobs_use_only_the_share(self) -> None:
        def no_cpu_machine(raw: dict[str, Any]) -> None:
            del raw["machines"]["cpu1"]

        config = config_of(no_cpu_machine)
        self.assertEqual(run(f"{{{BATCH}}}", None, 1000, config)[:3], (0, "", "cpu-on-gpu"))
        code, message, *_ = run(f"{{{BATCH}, cpus_per_task=5}}", None, 1000, config)
        self.assertEqual(code, 1)
        self.assertIn("at most 4 CPUs and 1024 MiB per CPU", message)

    def test_nodelist_and_exclude(self) -> None:
        config = config_of(None)
        # Naming the machine without GPUs keeps the job there; naming a GPU machine still tries cpu1 first.
        self.assertEqual(run(f'{{{BATCH}, req_nodes="cpu1"}}', None, 1000, config)[2:], ("cpu", "", "cpu1"))
        self.assertEqual(run(f'{{{BATCH}, req_nodes="gpu2"}}', None, 1000, config)[2:], ("cpu,cpu-on-gpu", "", ""))
        # --exclude cannot keep a job off cpu1; excluding the GPU machine leaves only cpu1.
        self.assertEqual(run(f'{{{BATCH}, exc_nodes="cpu1"}}', None, 1000, config)[2:4], ("cpu,cpu-on-gpu", ""))
        self.assertEqual(run(f'{{{BATCH}, exc_nodes="gpu2"}}', None, 1000, config)[2:4], ("cpu", "gpu2"))

    def test_users_cannot_change_a_pending_job(self) -> None:
        config = config_of(None)
        record = '{partition="cpu,cpu-on-gpu", time_limit=60}'
        for request in ['{exc_nodes="cpu1"}', '{req_nodes="gpu2"}', "{min_mem_per_node=4096}"]:
            with self.subTest(request=request):
                code, message, *_ = run(request, record, 1000, config)
                self.assertEqual(code, 1)
                self.assertIn("cannot be changed after submission", message)
                self.assertEqual(run(request, record, 0, config)[0], 0)
        code, message, *_ = run('{tres_per_node="gres/gpu:0"}', '{partition="main", time_limit=60}', 1000, config)
        self.assertEqual((code, "GPU requests cannot be changed" in message), (1, True))


if __name__ == "__main__":
    unittest.main()

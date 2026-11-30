# TODO

## Reliability

- [ ] **Restart order, Slurm service retries, controller-down alerts.**
  - Wherever nanoHPC restarts these services (deploy handlers, updates, and the weekly restarts below):
    mariadb, then slurmdbd, then slurmctld last, and slurmctld only once `sacctmgr show cluster` answers
    within 120 s. If it never answers, leave slurmctld alone and fail. A slurmctld started while slurmdbd
    refuses connections can crash and stay down.
  - A `slurm-service-retry` timer on the front node: a failed slurmdbd or slurmctld is started again every
    minute for 1 h, then hourly up to 24 h, then daily up to a week. It does nothing while fenced
    (`nanohpc-front-fence`).
  - `front-switch` / `front-back` steps: clear a failed state of the Slurm units before the fence is released.
  - `cluster-monitor-snapshot`: when `scontrol` fails, still write `status.json`, with the controller marked
    as not answering, compute machines Unknown and no jobs.
  - Slack watch: one post after the controller has not answered for 30 min, and one when it answers again.
    The same for a `status.json` older than 30 min. Needs Attention waits 30 min instead of 5.
- [ ] **Weekly service restarts so security updates take effect.** `needrestart` installed with no automatic
  restarts, and a weekly timer that restarts the services needrestart lists. It skips them while partitions
  are not UP, never reboots, and reports in the weekly Slack summary. Include the restart order above from
  the start. nanoHPC today only uses `NEEDRESTART_MODE=l` inside `nanohpc update`.
- [ ] **user-check false alarm from the nightly scratch cleanup.** The scratch role runs `scratch-cleanup` /
  `scratch-job-cleanup` as each user with `runuser` (`src/nanohpc/ansible/roles/scratch/tasks/users.yml:54`).
  runuser's PAM has no pam_systemd, so those processes stay in the unit's cgroup and `cluster-user-check`
  reports them as work outside a job. Skip processes whose cgroup is the scratch-cleanup unit's
  (`/system.slice/<unit>.service`). The same script in any other cgroup must still be reported. Add tests
  for both cases.

## Versions

- [ ] **Always use the latest release of the downloaded programs.** Grafana, Prometheus, Alertmanager,
  node_exporter and the rest should follow their most recent release, so security fixes arrive without
  anyone changing a version by hand. A weekly job looks for new releases, updates the version and SHA-256
  pins, runs the tests, deploys through auto-deploy and reports in the weekly Slack summary. Dry runs never
  start the timer, and test fixtures follow the pins. Decide how this fits the pins in
  `src/nanohpc/deploy.py` (a GitHub workflow that opens a PR may suit an open-source tool better than an
  update on the cluster).

## Scheduling policy

- [ ] **A CPU track.** Jobs that ask for no GPU should have their own track: they go to the CPU-only machines
  and do not take GPU machines away from GPU jobs. Give CPU jobs their own default memory per CPU, and a
  job template for them in the user docs.
- [ ] **Fair-share that counts CPU time for jobs without a GPU.** nanoHPC bills only GPUs
  (`CPU=0,Mem=0,GRES/gpu=1`, `src/nanohpc/render.py:175`), so CPU-only jobs never affect fair-share. Add a
  per-partition (or policy) CPU billing weight, for example 32 CPU-hours as 1 GPU-hour
  (`TRESBillingWeights=CPU=0.03125`). Show it in the website's ranking text, and test it. Also consider a
  longer default for `policy.fairshare_half_life` (now 45 days).

## Website

- [ ] **Show CPU-only machines properly.** Map shows "used/total CPUs" for a machine without GPUs. Machine
  tables say Active with Free GPUs "—". The card has no GPU section. A GPU that Slurm does not schedule is
  not listed or counted in the GPU totals. Covers the snapshot, the Grafana machines dashboard and the
  website (`cluster-map`, `machines`, `guide`), with a browser test. Check what nanoHPC already does for
  CPU-only machines first.

## Security

- [ ] **CrowdSec community blocklist without sharing (optional).** Each machine registers itself (no account)
  and pulls the community list, with sharing, usage statistics and other lists off. The Security page gets
  separate "Our CrowdSec blocks" and "Community list" boxes, and dropped traffic is split by list. nanoHPC
  currently never registers (`roles/crowdsec/tasks/main.yml:1-3`). It should be a `crowdsec.community_list`
  setting that is off by default, with docs saying what registering sends.
- [ ] **Security page labels.** SSH refused, CrowdSec blocks and dropped in separate boxes, with one line
  explaining them, and top countries as a list.
- [ ] **Tailscale join playbook and user docs.** An optional playbook that joins machines to a tailnet, plus
  a user-docs section on connecting through it. Also a rule allowing SSH from an internal network on
  compute machines, as a fallback if Tailscale fails. This would be an optional `cluster.yml` section, plus
  a generic `firewall extra allows` setting.

## Slack agent

- [ ] **No raw diff in Slack before Approve.** `propose_push` should post the commit message and the changed
  files (`--stat`), not the whole diff, which floods the thread
  (`src/nanohpc/files/nanohpc-agent:577-579`).
- [ ] **Cluster admins as approvers.** Consider making `agent.approvers` default to `cluster.admins` when it
  is empty.

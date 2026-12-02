/** Canonical content for the website guide, policy explanation, and Markdown copies. */
import type { SiteSettings } from './site'

export type GuideBlock =
  | { kind: 'heading'; text: string }
  | { kind: 'paragraph'; text: string }
  | { kind: 'code'; text: string }
  | { kind: 'pair'; do: string; dont: string }
  | { kind: 'links'; items: { label: string; href: string }[] }
  | { kind: 'downloads'; items: { file: string; description: string }[] }
  // The cluster's partitions: live from status.json on the page, a pointer to the policy page in Markdown.
  | { kind: 'partitions' }

/** Column is the desktop column; narrow screens show steps in list order. */
export type GuideStep = { title: string; column: 'left' | 'right'; blocks: GuideBlock[] }
/** The How to page shows one tabbed panel per entry, in this order. */
export const guidePanels = ['Jobs examples', 'Batch vs interactive', 'Shared vs scratch', 'Other settings'] as const
export type GuidePanel = typeof guidePanels[number]
/** Short text shown under a panel's heading, before its tabs. */
export const panelIntros: Partial<Record<GuidePanel, string>> = {
  'Shared vs scratch': 'Shared mode works on project files in your home; scratch mode works on a private copy on the compute machine. The tabs explain each way and its trade-offs.',
}
export type GuideTopic = { title: string; panel: GuidePanel; group?: string; text: string; whenToUse?: string; command: string }

/** The cluster's own values in the guide, as text. */
export type GuideValues = {
  cluster_name: string
  login_address: string
  login_note: string
  tailscale_note: string
  home_quota_soft_gb: string
  home_quota_hard_gb: string
  scratch_cleanup_days: string
  interactive_machine_rule?: string
  cpu_job_rule?: string
  fairshare_rule?: string
  priority_rule: string
  resubmit_rule: string
}

/** Placeholders for docs.md and policy.md; the deploy replaces each {{name}} with the value from site.json. */
export const templateValues: GuideValues = {
  cluster_name: '{{cluster_name}}',
  login_address: '{{login_address}}',
  login_note: '{{login_note}}',
  tailscale_note: '{{tailscale_note}}',
  home_quota_soft_gb: '{{home_quota_soft_gb}}',
  home_quota_hard_gb: '{{home_quota_hard_gb}}',
  scratch_cleanup_days: '{{scratch_cleanup_days}}',
  interactive_machine_rule: '{{interactive_machine_rule}}',
  cpu_job_rule: '{{cpu_job_rule}}',
  fairshare_rule: '{{fairshare_rule}}',
  priority_rule: '{{priority_rule}}',
  resubmit_rule: '{{resubmit_rule}}',
}

/** The page's values, from site.json. */
export function siteValues(site: SiteSettings): GuideValues {
  return {
    cluster_name: site.cluster_name,
    login_address: site.login_address,
    login_note: site.login_note ?? '',
    tailscale_note: site.tailscale_note ?? '',
    home_quota_soft_gb: String(site.home_quota_soft_gb),
    home_quota_hard_gb: String(site.home_quota_hard_gb),
    scratch_cleanup_days: String(site.scratch_cleanup_days),
    interactive_machine_rule: site.interactive_machine_rule ?? '',
    cpu_job_rule: site.cpu_job_rule ?? '',
    fairshare_rule: site.fairshare_rule ?? '',
    priority_rule: site.priority_rule,
    resubmit_rule: site.resubmit_rule,
  }
}

/** The setup and submission steps, filled with the cluster's values. */
export function guideSteps(values: GuideValues): GuideStep[] {
  const name = values.cluster_name
  return [
    { title: '0. Setup', column: 'left', blocks: [
      { kind: 'heading', text: `SSH access to ${name}` },
      { kind: 'paragraph', text: 'On your laptop, use an existing SSH key or create one at an unused path:' },
      { kind: 'code', text: `ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_${name}` },
      { kind: 'paragraph', text: `Send the public key (.pub) to the cluster admin and ask for an account on the ${name} front node. Keep the private key on your laptop. Add your assigned username and key path to ~/.ssh/config:` },
      { kind: 'code', text: `Host ${name}\n    HostName ${values.login_address}\n    User USER\n    IdentityFile ~/.ssh/id_ed25519_${name}` },
      ...(values.login_note ? [{ kind: 'paragraph' as const, text: values.login_note }] : []),
      ...(values.tailscale_note ? [{ kind: 'paragraph' as const, text: values.tailscale_note }] : []),
    ] },
    { title: `1. SSH into ${name}`, column: 'right', blocks: [
      { kind: 'code', text: `ssh -A ${name}` },
      { kind: 'heading', text: `Get your code onto ${name}` },
      { kind: 'paragraph', text: `Forward your laptop’s SSH agent, then clone or pull from GitHub. This uses your loaded laptop key without copying its private key to ${name}. To skip the -A, add ForwardAgent yes under Host ${name} in ~/.ssh/config. Only forward your agent to a machine you trust. (Other options: a read-only deploy key for one repository, or gh auth login on ${name}.)` },
      { kind: 'code', text: 'git clone git@github.com:OWNER/REPOSITORY.git\ncd REPOSITORY' },
    ] },
    { title: '2. Submit a job', column: 'right', blocks: [
      { kind: 'paragraph', text: 'A job script asks Slurm for resources, then runs your commands. A job goes to the default partition unless you name another one with --partition. Each partition has a maximum run time; if you leave out --time, a job gets that maximum. Default memory per CPU and CPUs per GPU are also set per partition, and memory is enforced.' },
      { kind: 'partitions' },
      ...(values.interactive_machine_rule ? [{ kind: 'paragraph' as const, text: values.interactive_machine_rule }] : []),
      ...(values.cpu_job_rule ? [{ kind: 'paragraph' as const, text: values.cpu_job_rule }] : []),
      { kind: 'heading', text: 'job.sh: save this file in your project' },
      { kind: 'code', text: '#!/bin/bash\n#SBATCH --gpus=1\n#SBATCH --time=00:05:00\n\nset -euo pipefail\nuv run --locked python script.py' },
      { kind: 'paragraph', text: 'set -euo pipefail stops the script when a command fails, an unset variable is used, or a command in a pipeline fails. Replace uv run --locked python script.py with the command that runs your code. uv is installed on the front node and the compute machines. If jobs have outbound internet access, uv can download locked packages; downloads use job time. Use nvidia-smi when you only want to check the GPU assigned to the job.' },
      { kind: 'heading', text: 'Terminal: type these commands after saving job.sh' },
      { kind: 'code', text: 'cd ~/YOUR_PROJECT\nsbatch job.sh' },
      { kind: 'paragraph', text: 'Shared vs scratch below explains where to submit from and the trade-offs of each way.' },
    ] },
    { title: 'Example job scripts', column: 'left', blocks: [
      { kind: 'downloads', items: [
        { file: 'gpu-check-job.sh', description: 'one GPU, checks the assigned GPU.' },
        { file: 'one-gpu-uv-job.sh', description: 'one GPU, runs a uv Python script.' },
        { file: 'four-gpu-torchrun-job.sh', description: 'four GPUs, runs PyTorch distributed training.' },
        { file: 'cpu-memory-job.sh', description: 'one GPU with explicit CPU and RAM requests.' },
        { file: 'interactive-notebook.sh', description: 'Jupyter or browser-based VS Code inside an interactive job.' },
      ] },
    ] },
    { title: "Do's and don'ts", column: 'left', blocks: [
      { kind: 'pair', do: 'run installs, large downloads, Jupyter, and browser-based VS Code inside a batch job or an interactive shell on a compute machine. Keep notebook sessions protected by their token. Desktop VS Code can connect to an Existing Jupyter Server in a job.',
        dont: `run heavy or long-lived work on ${name}; the front node is shared by everyone. Do not leave personal services, crontabs, or open ports there. Desktop VS Code Remote-SSH cannot connect to the front node because SSH forwarding is limited to compute machines.` },
    ] },
  ]
}

/** The tabbed reference topics, filled with the cluster's values. */
export function guideTopics(values: GuideValues): GuideTopic[] {
  return [
    { title: 'Batch job', panel: 'Batch vs interactive', text: 'Save your commands in a job script and submit it with sbatch, preferably from a git worktree (see Shared vs scratch). Slurm starts it when the requested resources are free, in the default partition unless you name another one, and stops it at its time limit. You can log out while it waits or runs; its output goes to the file named by --output.', whenToUse: 'training runs, sweeps, and anything that runs without you watching it.', command: 'cd ~/YOUR_PROJECT/.worktrees/RUN\nsbatch job.sh\nsqueue --me' },
    { title: 'Interactive shell', panel: 'Batch vs interactive', text: `Run srun once, on the ${values.cluster_name} front node. Partitions set up for interactive shells accept only this command form. Replace PARTITION with such a partition; the Cluster policy page lists the partitions. You can change the resource amounts and time. Slurm waits for those resources, selects the compute node, and opens Bash there. The name after @ in your prompt changes from the front node’s name to the compute node’s name: that is how you know you are now on the compute node. This shell already has the GPUs you asked for, in any folder you cd to. Go to your project in this shell and run your code. There is no need to run srun again, for example after cd to your project: the second srun only waits for the GPUs this shell already has, until the job ends. Exit the shell to release the resources. The shell lives in your terminal: if you close the terminal or lose SSH, the shell and its job end. For work that must keep running, use a batch job. The -l in bash -l starts a login shell: it reads /etc/profile and your ~/.bash_profile, so the shell is set up like a normal SSH login (your PATH, conda, and so on). Direct SSH to compute nodes is for administrators only.`, whenToUse: 'debugging, short tests, and checking that your code and environment work on a GPU before you submit a long batch job.', command: `# 1. On the ${values.cluster_name} front node: get a shell on a compute node\nsrun --partition=PARTITION --gpus=1 --cpus-per-task=4 --time=01:00:00 --pty bash -l\n\n# 2. The prompt changes to the compute node’s name.\n#    This shell has the GPU. Go to your project and run your code:\ncd ~/YOUR_PROJECT\nuv run --locked python script.py\n#    Not srun again here: it would wait for the GPU this shell already has.\n\n# 3. When done, release the GPU:\nexit` },
    { title: 'With a git worktree', panel: 'Shared vs scratch', group: 'Shared mode', text: 'Make a separate git worktree for each run and submit from it with sbatch. The job runs that fixed copy of the code, so you can keep editing and pulling in your main checkout. The worktree holds the last commit only, so commit your changes first, and add .worktrees/ and logs/ to .gitignore. Write results to an absolute path in your home outside the worktree, such as $HOME/YOUR_PROJECT/results: they are saved as the job writes them, and a job stopped at its time limit loses only the work in progress. Cost: each worktree is a full copy of the code in your home, and uv sync builds a separate .venv in it. The job reads both over the network, and building the .venv copies the whole environment into your home, which takes job time for large packages such as PyTorch. Remove the worktree when the job has ended; git worktree remove refuses if it holds files you have not committed.', whenToUse: 'most jobs: training runs and sweeps, especially long ones or many at once while you keep changing the code.', command: 'cd ~/YOUR_PROJECT\nmkdir -p logs\nRUN=.worktrees/$(date +%Y%m%d-%H%M%S)\ngit worktree add --detach "$RUN"\n(cd "$RUN" && sbatch --output="$HOME/YOUR_PROJECT/logs/job-%j.log" job.sh)\n\n# After the job has ended:\ngit worktree remove "$RUN"' },
    { title: 'Plain', panel: 'Shared vs scratch', group: 'Shared mode', text: 'Use this when you want the job to read and write the shared project directly. There is no project copy or output copy-back. A git pull, branch switch, or file edit can change code used by processes that start later in a pending or running job.', whenToUse: 'jobs that spend their time on CPU or GPU work and read or write few files, when you will not edit the project while the job waits or runs.', command: 'cd ~/YOUR_PROJECT\nsbatch job.sh' },
    { title: 'With local scratch', panel: 'Shared vs scratch', group: 'Shared mode', text: `Keep code and results in your home, and put large datasets and temporary files on the compute machine’s local disk. Add these lines to job.sh. stage-dataset --private copies a dataset folder from your home (path relative to your home) to local scratch once, and later jobs on the same machine reuse it. If the administrator set up shared datasets, use stage-dataset --shared NAME to copy one from the read-only /shared/datasets area into your private local scratch. A staged copy that no job has used for ${values.scratch_cleanup_days} days is deleted automatically. Files in TMPDIR are not copied back; the last line deletes them.`, whenToUse: 'large datasets that are read many times, or jobs that write many temporary files, where reading and writing over the shared home would slow the job.', command: 'export TMPDIR=/scratch/$USER/tmp/$SLURM_JOB_ID\nmkdir -p "$TMPDIR"\nDATA=$(stage-dataset --private datasets/MY_DATASET)\nuv run --locked python train.py --data "$DATA" --output "$HOME/YOUR_PROJECT/results/$SLURM_JOB_ID"\nrm -rf "$TMPDIR"' },
    { title: 'Basic', panel: 'Shared vs scratch', group: 'Scratch mode', text: 'Use this when you want a private project copy while the job runs. cluster-submit copies Git-tracked files when the job starts, including uncommitted edits. Changes made while the job waits may be copied; later changes do not affect the running copy. Add #CLUSTER include= for other inputs and #CLUSTER copy-back= for results to return, including after an application failure. Git commands such as git rev-parse do not work in the scratch copy, which has no .git folder. --mode is required (--mode=shared is the same as plain sbatch). sbatch options go before the script in the --name=value form, for example cluster-submit --mode=scratch --output=$HOME/YOUR_PROJECT/logs/job-%j.log job.sh.', whenToUse: 'projects with many small files or heavy reading and writing inside the project folder, or when the job should use a fixed copy of the project including uncommitted edits.', command: 'cd ~/YOUR_PROJECT\ncluster-submit --mode=scratch job.sh' },
    { title: 'Results in home', panel: 'Shared vs scratch', group: 'Scratch mode', text: 'Run from a private scratch copy, but write results and checkpoints to an absolute path in your home. They are saved as the job writes them, so they do not depend on copy-back at the end of the job, and a time limit or crash loses only the work in progress. These paths need no #CLUSTER copy-back= line.', whenToUse: 'long scratch-mode runs whose checkpoints you cannot afford to lose.', command: '#!/bin/bash\n#SBATCH --gpus=1\n#SBATCH --time=12:00:00\n#SBATCH --output=training-%j.log\nset -euo pipefail\nuv run --locked python train.py --output "$HOME/YOUR_PROJECT/results/$SLURM_JOB_ID"\n\n# Submit with:\n# cd ~/YOUR_PROJECT\n# cluster-submit --mode=scratch job.sh' },
    { title: 'Inputs and outputs', panel: 'Shared vs scratch', group: 'Scratch mode', text: 'For scratch mode. Add these lines to the job script. Outputs return to the same relative path inside the original project. Choose a different output directory for each run. Non-Git projects need explicit inputs.', command: '#CLUSTER include=datasets/small-test\n#CLUSTER copy-back=results/' },
    { title: 'Recover partial results', panel: 'Shared vs scratch', group: 'Scratch mode', text: 'For scratch mode. Failed jobs attempt to return declared outputs and keep their scratch directory. Read the job log for the recovery path. Node loss or forced termination can prevent copy-back. Write important checkpoints to your experiment’s persistent output path during execution.', command: 'less training-JOB_ID.log' },
    { title: 'Inspect your jobs', panel: 'Other settings', text: 'squeue shows queued and running jobs. sacct includes completed jobs. sstat shows CPU and memory use so far. An overlapping job step can inspect the assigned GPUs. seff is not installed; use sacct and sstat. Terminal output files and application checkpoints are separate outputs.', command: 'squeue --me\nsacct --starttime today --format=JobID,JobName,State,Elapsed,AllocTRES\nsstat -j JOB_ID.batch --format=JobID,AveCPU,MaxRSS\nsrun --jobid=JOB_ID --overlap nvidia-smi\nless training-JOB_ID.log' },
    { title: 'Home space', panel: 'Other settings', text: `Your home is shared between the front and compute machines. Your usage appears privately when you log in. At ${values.home_quota_soft_gb} GB, the login box shows a notice. At ${values.home_quota_hard_gb} GB, new jobs wait until you clear space. Running jobs continue, and writing to your home stays possible. Keep large temporary data on local scratch.`, command: 'du -sh "$HOME"\ndu -h -d 1 "$HOME" | sort -h' },
    { title: 'GPU software', panel: 'Other settings', text: 'The NVIDIA driver is installed on GPU machines. Check the assigned GPU and available driver from inside a job. Use the Machines page for the GPU model and memory on each machine.', command: 'nvidia-smi' },
    { title: 'Containers', panel: 'Other settings', text: 'Apptainer runs containers inside Slurm jobs as your user, with no Docker daemon or root account in the container. It can use Docker registry images and existing Singularity .sif files. Add --nv for a GPU job; Slurm still controls which GPUs that job can use. Downloaded images and package data use your normal cache and storage settings.', command: '# Inside a GPU job or interactive shell:\napptainer exec --nv docker://nvidia/cuda:13.0.0-base-ubuntu22.04 nvidia-smi -L\n\n# Reuse a local image:\napptainer pull pytorch.sif docker://pytorch/pytorch\napptainer exec --nv pytorch.sif python train.py' },
    { title: 'Interactive notebooks', panel: 'Other settings', text: 'Download interactive-notebook.sh to your laptop, copy it into your shared home on the cluster, then open an interactive Slurm shell on a compute machine. The helper starts Jupyter or browser-based VS Code and prints an SSH tunnel command to run on your laptop. Desktop VS Code Remote-SSH cannot connect to the front node because SSH forwarding is limited to compute machines. Use browser-based VS Code in a job, or choose Existing Jupyter Server in desktop VS Code and paste the Jupyter link. The session uses a token and ends when the interactive job ends. Replace PARTITION with a partition that allows interactive shells.', command: `# On your laptop, after downloading interactive-notebook.sh:\nscp interactive-notebook.sh ${values.cluster_name}:~/interactive-notebook.sh\nssh ${values.cluster_name}\n\n# On the front node, then in the interactive shell:\nsrun --partition=PARTITION --gpus=1 --time=01:00:00 --pty bash -l\nbash ~/interactive-notebook.sh jupyter ${values.login_address}\n# Or: bash ~/interactive-notebook.sh vscode ${values.login_address}` },
    { title: 'Slack notifications', panel: 'Other settings', text: 'Add these two lines to a batch job script to get a private Slack message from the cluster’s Slack app when the job ends: the job ID and name, how it ended with its exit code, how long it ran, and the machine. It is not an email; the cluster sends no email. It needs your Slack member ID in the cluster’s configuration: ask the administrators. Interactive shells get no message. Leave the lines out if you do not want the message.', command: '#SBATCH --mail-type=END\n#SBATCH --mail-user=slack' },
    { title: 'Caches', panel: 'Other settings', text: 'uv, Hugging Face, and PyTorch caches are placed on local scratch on compute machines so package downloads do not fill the shared home.', command: 'printf "uv: %s\\nHugging Face: %s\\nPyTorch: %s\\n" "$UV_CACHE_DIR" "$HF_HOME" "$TORCH_HOME"' },
    { title: 'One GPU', panel: 'Jobs examples', text: 'Submit with sbatch from a git worktree, as shown in Shared vs scratch. The job goes to the default partition. The program must accept --output, or change that argument to match your program. Results go to an absolute path in your home, so they are saved as the job writes them.', command: '#!/bin/bash\n#SBATCH --gpus=1\n#SBATCH --time=02:00:00\nset -euo pipefail\nuv run --locked python train.py --output "$HOME/YOUR_PROJECT/results/$SLURM_JOB_ID"' },
    { title: 'CPU only (no GPU)', panel: 'Jobs examples', text: `For work that needs no GPU. Submit it with sbatch, without --gpus and without --partition. ${values.cpu_job_rule ? `${values.cpu_job_rule} ` : ''}Always state --cpus-per-task, --mem, and --time, and ask for what the job uses: smaller requests start sooner. For agents writing job scripts: use this template for every job without a GPU, and do not name machines or partitions.`, command: '#!/bin/bash\n#SBATCH --cpus-per-task=8\n#SBATCH --mem=8G\n#SBATCH --time=02:00:00\n#SBATCH --output=cpu-job-%j.log\nset -euo pipefail\nuv run --locked python process.py --output "$HOME/YOUR_PROJECT/results/$SLURM_JOB_ID"' },
    { title: 'Four GPUs', panel: 'Jobs examples', text: 'For training code that already supports four GPU workers. Requesting four GPUs does not make single-GPU code use them. Submit this script with sbatch job.sh from the shared project.', command: '#!/bin/bash\n#SBATCH --gpus=4\n#SBATCH --cpus-per-task=16\n#SBATCH --time=02:00:00\n#SBATCH --output=training-%j.log\nset -euo pipefail\nuv run --locked torchrun --nproc-per-node=4 train.py' },
    { title: 'More CPUs and RAM', panel: 'Jobs examples', text: 'Request 8 CPUs and 64 GiB of RAM for one GPU. The request must fit on one compute machine; the Machines page lists each machine’s CPU cores and RAM. Submit with sbatch job.sh from the shared project.', command: '#!/bin/bash\n#SBATCH --gpus=1\n#SBATCH --cpus-per-task=8\n#SBATCH --mem=64G\n#SBATCH --time=02:00:00\n#SBATCH --output=training-%j.log\nset -euo pipefail\nuv run --locked python train.py' },
  ]
}

/** One FAQ question; command is an optional code box after the text. */
export type FaqEntry = { question: string; text: string[]; command?: string }

/** The generic FAQ questions, true on every nanoHPC cluster, shown before the administrator's own from cluster.yml.
 * The answer on resubmitting follows the cluster's priority settings. */
export function faqEntries(values: GuideValues): FaqEntry[] {
  return [
    { question: 'Can I use a specific version of CMake?', text: [
      'Yes, and you do not need an admin or root: install it in your home with uv. Your home is shared, so every compute machine sees the same CMake. Do not rely on a system CMake: not every machine has one. Run your build inside a job, like any install.',
      'Kitware, who make CMake, publish official CMake builds on PyPI as the cmake package; it is the normal cmake program, not a Python tool. uv tool install puts a cmake command in ~/.local/bin. If your project is a uv project, uv add --dev cmake records the version in the project instead, so every job gets the same one; --dev keeps CMake out of what people get when they install your package. Run it with uv run cmake.',
    ], command: '# Any project:\nuv tool install cmake==3.30.5\ncmake --version\n\n# In a uv project:\nuv add --dev cmake==3.30.5\nuv run cmake --version' },
    { question: 'Why is my job still pending?', text: [
      'squeue --me shows the reason in its last column. Resources: no machine has the CPUs, memory, or GPUs you asked for free yet. Priority: other jobs are ahead of yours; the Cluster policy page explains the ranking. A reason that starts with QOS: you reached a per-user limit of that partition or of the whole cluster, such as the most GPUs one user may have, listed on the Cluster policy page; the job starts when some of your other jobs end. AssocMaxJobsLimit: your home is over its limit; new jobs wait until you clear space. Your home usage shows when you log in.',
    ], command: 'squeue --me\nscontrol show job JOBID' },
    { question: 'My job ended with OUT_OF_MEMORY. What do I do?', text: [
      'Memory is enforced: a job that uses more memory than it asked for is stopped. Without --mem, a job gets the partition’s default memory per CPU, shown on the Cluster policy page. Ask for more with --mem; the request must fit on one machine, and the Machines page lists each machine’s RAM. sacct shows how much memory a finished job used (MaxRSS).',
    ], command: 'sacct -j JOBID --format=JobID,State,ReqMem,MaxRSS\n\n# In job.sh:\n#SBATCH --mem=64G' },
    { question: 'Can I do a dry run of a job before submitting it?', text: [
      'Yes: add --test-only to sbatch. Slurm checks your script and the resources it asks for, then prints when and on which machine the job would start. No job is submitted, nothing is reserved, and the script does not run. The same flag works with srun and salloc.',
      'If the machines are busy, it prints a later start time. That time is an estimate: it assumes running jobs use their full time limit, so the real start is often sooner. If no machine that is up can take the request (too many GPUs, too much memory or time), it prints the reason at once, for example Requested node configuration is not available. A machine that is down counts as not there.',
      'It cannot find errors inside your script, such as a wrong path or a missing package: for those, run a short real job.',
    ], command: 'sbatch --test-only job.sh\n# Example output:\n# sbatch: Job 1234 to start at 2026-11-06T15:46:21 using 4 processors on nodes NODE in partition PARTITION' },
    { question: 'If I cancel my job and resubmit it, do I lose priority?', text: [values.resubmit_rule] },
  ]
}

/** The Cluster policy page's ranking explanation; the short-job bonus and waiting-time sentences follow the cluster's settings. */
export function policyExplanation(values: GuideValues) {
  return {
    title: 'Queue ranking',
    text: `GPU-hours are allocated GPU count multiplied by runtime. ${values.fairshare_rule || 'CPU and RAM do not count. Usage counts half after the configured fair-share half-life.'} The more of the cluster’s recent usage you had compared with your equal share, the lower your fair-share factor. ${values.priority_rule} Running jobs are not interrupted by ranking, and priority does not guarantee a start time.`,
    command: 'sshare -al\nsprio',
    liveSummary: 'The partition names, default partition, time limits, and machines are live values. Open the website policy page for the current partition summary.',
  }
}

function markdownCode(value: string): string {
  return `\`\`\`bash\n${value}\n\`\`\``
}

function markdownBlock(block: GuideBlock): string {
  if (block.kind === 'heading') return `### ${block.text}`
  if (block.kind === 'paragraph') return block.text
  if (block.kind === 'code') return markdownCode(block.text)
  if (block.kind === 'pair') return `Do: ${block.do}\n\nDon't: ${block.dont}`
  if (block.kind === 'links') return block.items.map((item) => `[${item.label}](${item.href})`).join(' · ')
  if (block.kind === 'partitions') return 'The partitions, their time limits, and their machines are live values: see them on the [Cluster policy page](./#policy).'
  return block.items.map((item) => `- [Download ${item.file}](job-examples/${item.file}): ${item.description}`).join('\n')
}

/** Generate the plain Markdown view from the same content rendered by the guide. Links are relative to the page. */
export function docsMarkdown(values: GuideValues): string {
  const steps = guideSteps(values).map((step) => `## ${step.title}\n\n${step.blocks.map(markdownBlock).join('\n\n')}`).join('\n\n')
  const topics = guidePanels.map((panel) => {
    const selected = guideTopics(values).filter((topic) => topic.panel === panel)
    const intro = panelIntros[panel] ? `${panelIntros[panel]}\n\n` : ''
    return `## ${panel}\n\n${intro}${selected.map((topic) => `### ${topic.group ? `${topic.group}: ` : ''}${topic.title}\n\n${topic.text}${topic.whenToUse ? `\n\nWhen to use: ${topic.whenToUse}` : ''}\n\n${markdownCode(topic.command)}`).join('\n\n')}`
  }).join('\n\n')
  return `# ${values.cluster_name} documentation\n\n> Plain Markdown copy of the How to page.\n\n[Open the website view](./#docs)\n\n${steps}\n\n${topics}\n`
}

/** Generate the static policy explanation, with the changing partition data left live. */
export function policyMarkdown(values: GuideValues): string {
  const explanation = policyExplanation(values)
  return `# ${values.cluster_name} cluster policy\n\n> Static explanation of queue policy. The partition summary changes with Slurm, so read it on the website.\n\n[Open the live policy page](./#policy)\n\n## ${explanation.title}\n\n${explanation.text}\n\n${markdownCode(explanation.command)}\n\n## Live partition summary\n\n${explanation.liveSummary}\n`
}

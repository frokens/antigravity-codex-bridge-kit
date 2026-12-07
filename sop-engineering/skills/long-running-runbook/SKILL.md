---
name: long-running-runbook
description: Start or supervise long-running tasks that need ongoing monitoring, resource controls, or recovery, including training, solvers, and expensive experiments.
---

# Long-Running Runbook

Use this skill when a task needs ongoing monitoring, resource controls, or recovery. Duration alone does not require adding a run framework to an existing test command. Reuse the runner's logs, run identity, exit status, and completion notification; add only missing observability needed for this task.

## Core Rule

Do not start a real long run blindly. First make the run observable, resumable, and cheap to debug.

## Before The Run

State assumptions and success criteria:

- what command will run;
- why it may take a long time;
- what success means;
- what failure signals require stopping;
- what artifacts should be produced.

Before launching, use the smallest relevant compile/build or smoke check when changed code or unverified dependencies create a concrete startup risk. Reuse still-applicable checks already completed for this run:

```bash
cmake --preset release
cmake --build --preset release
```

Adapt the smoke commands to the repo, but include the smallest meaningful checks:

```bash
./build/<probe-or-version-command> --help
./build/<validator-or-test-command> --help
./build/<solver> --config <smoke-config>
```

If compile, smoke, or validation fails, do not start the long run. Fix the smallest concrete issue first.

## Run Directory

Reuse the existing run id and artifact directory. If the task needs durable run artifacts and the runner does not provide them, create them; the following directory layout is an example, not a requirement to create unused folders:

```bash
RUN_ID="$(date +%Y%m%d_%H%M%S)_<short_label>"
RUN_DIR="artifacts/runs/${RUN_ID}"
mkdir -p "$RUN_DIR"/{logs,checkpoints,lp,reports,solutions,config}
```

Before launch, write or describe a manifest containing:

```text
run_id
cwd
exact command
start time
expected runtime range
input/config paths
important environment variables
solver/build version when relevant
time/gap/memory limits
random seed
checkpoint/resume policy
stop conditions
```

## Logs And Checkpoints

Reuse existing equivalents and prepare only the missing artifacts needed for the run. The following is an example for an expensive resumable experiment; ordinary tests need captured output and a reliable terminal status, not a new JSONL/checkpoint system:

```text
artifacts/runs/<RUN_ID>/logs/run.log
artifacts/runs/<RUN_ID>/logs/events.jsonl
artifacts/runs/<RUN_ID>/logs/cplex.log or tool-specific solver log when relevant
artifacts/runs/<RUN_ID>/checkpoints/
artifacts/runs/<RUN_ID>/run.pid
artifacts/runs/<RUN_ID>/exit_code.txt
```

The human log should explain stages and errors. The JSONL log should contain structured progress events with elapsed time, stage, objective/metric if any, memory, status, and checkpoint path.

For expensive iterative work, checkpoint enough state to resume:

- best incumbent or output so far;
- current stage/window/epoch/iteration;
- random seed/RNG state;
- generated column pool/model state when relevant;
- config snapshot;
- latest validation summary.

Write checkpoints atomically: write a temporary file, close it, then rename it to the final checkpoint path.

## Tell The User Before Launch

Before starting the run, tell the user:

- run id;
- predicted runtime range and why;
- exact command;
- log locations;
- checkpoint location;
- tail commands;
- early and later monitoring cadence;
- severe-error stop rules.

Provide a useful log-viewing command when file logs exist, for example:

```bash
tail -f artifacts/runs/<RUN_ID>/logs/run.log
tail -f artifacts/runs/<RUN_ID>/logs/events.jsonl
```

If there is a summary file:

```bash
tail -n 80 artifacts/runs/<RUN_ID>/reports/latest_summary.txt
```

## Launch Pattern

Use a process shape that records the pid and exit code:

```bash
(
  set -o pipefail
  <long-command> 2>&1 | tee "$RUN_DIR/logs/run.log"
  echo "${PIPESTATUS[0]}" > "$RUN_DIR/exit_code.txt"
) &
echo "$!" > "$RUN_DIR/run.pid"
```

If the shell does not support `PIPESTATUS`, use a small wrapper script or the program's own logging to record the real exit code.

## Monitoring Cadence

Do not stare continuously. Do not use a blind fixed wait that delays return after the process already finished.

The intervals below are examples for detailed progress inspection, not blocking sleep durations. Prefer completion events or process waits that return early on exit, and obey the active tool's shorter wait limits. If only polling is available, state its detection delay and choose the interval for the task's responsiveness needs; do not promise immediate exit detection.

Use adaptive progress checks:

```text
first check: 10-30 seconds after launch
second check: 1-2 minutes after launch
third check: 5 minutes after launch
then:
  expected < 30 minutes: every 3-5 minutes
  expected 30-120 minutes: every 10-15 minutes
  expected > 2 hours: every 20-30 minutes
```

At each check, first test whether the process already exited:

```bash
ps -p "$(cat "$RUN_DIR/run.pid")"
```

When exit is detected or a completion event arrives, collect status and report without waiting for the next detailed progress inspection.

For schedulers or remote batch systems, keep status queries sparse enough not to overload the scheduler.

## Stop Rules

Stop only the process launched for this run id, preserve artifacts, and fix before rerunning if:

- compile/smoke failed but the long run was started;
- the program crashes, segfaults, or throws uncaught exceptions;
- no heartbeat/progress appears for more than 3 expected heartbeat intervals;
- memory exceeds the soft cap and checkpoint/finalize cannot recover;
- validation reports hard errors on accepted output;
- a model that should always have fallback variables becomes infeasible;
- logs show corrupted checkpoint, NaN objective, impossible counts, or write failures.

After a failure stop, summarize the issue and preserve logs. Fix and rerun affected checks within the authorized scope; resume or retry only with a root-cause-directed change and within the run's resource budget. Do not restart after a user-requested stop, retry without new evidence, or expand the budget without authorization.

## Final Report

When the run finishes, fails, or is stopped, report:

```text
run_id
status and exit code
elapsed time
best objective/metric
solver status/gap/time if relevant
validator/test status
good signals
problem signals
artifact paths
resume command if applicable
next smallest action
```

Good signals include clean build, smoke pass, regular heartbeat, feasible incumbent, improving objective/metric, successful checkpoint, and validator/test pass.

Problem signals include no progress, unexpected infeasibility, validator hard errors, memory growth, repeated solver stagnation, checkpoint failure, and artifact write failure.

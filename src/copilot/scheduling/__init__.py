"""Copilot scheduling subsystem.

Owns recurring analysed-report jobs:
  - SQLite-backed `ScheduledJob` storage (cron expression + payload).
  - An async loop (`Scheduler.run`) that fires due jobs and dispatches them
    to a pluggable executor (Slack-posting analysed report by default).

A schedule is registered through the orchestrator's `copilot_schedule_report`
tool and recorded in the artifact registry as `ArtifactKind.SCHEDULE`.
"""

from copilot.scheduling.scheduler import (
    ScheduledJob,
    ScheduleStore,
    Scheduler,
    ScheduleExecutor,
)

__all__ = [
    "ScheduledJob",
    "ScheduleStore",
    "Scheduler",
    "ScheduleExecutor",
]

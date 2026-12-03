"""Sleep until the next pending Instagram post: `python -m publisher.wait`.

GitHub's hourly cron runs hours late or not at all, so each publish job waits for the next post itself and
then dispatches the next job (see .github/workflows/publish.yml). Writes `has_pending` and `wait` to
$GITHUB_OUTPUT when set.

While it sleeps it pulls the queue every CHECK_EVERY seconds: a post queued earlier than the one it waits for
(an extra or a repost) wakes it up instead of waiting behind it (2026-12-03: a 14h repost would have gone out
at 17h53, because the job holding the `publish` concurrency group slept towards the 19h post).
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from shared.post_queue import QUEUE_PATH, load_queue
from shared.timeutil import now_local, parse_time

MAX_WAIT = 5 * 3600  # GitHub kills a job after 6 h; leave room for setup and publishing
RETRY_WAIT = 30 * 60  # a post still pending after its attempt is retried later, never in a tight loop
CHECK_EVERY = 10 * 60  # how often a sleeping job looks for posts queued after it started waiting


def next_wait(queue: list[dict], now) -> int | None:
    """Seconds to sleep before the next Instagram post is due, or None when nothing is pending."""
    pending = [parse_time(entry["scheduled_at"]) for entry in queue
               if entry["platforms"].get("instagram", {}).get("status") == "pending"]
    if not pending:
        return None
    seconds = (min(pending) - now).total_seconds()
    return RETRY_WAIT if seconds <= 0 else min(int(seconds) + 1, MAX_WAIT)


def write_github_output(path: Path, **values) -> None:
    with open(path, "a", encoding="utf-8") as out:
        for key, value in values.items():
            out.write(f"{key}={str(value).lower() if isinstance(value, bool) else value}\n")


def _pending(queue: list[dict]) -> dict[str, str]:
    return {entry["id"]: entry["scheduled_at"] for entry in queue
            if entry["platforms"].get("instagram", {}).get("status") == "pending"}


def new_due_in(before: dict[str, str], queue: list[dict], now) -> float | None:
    """Seconds until the earliest pending post that was not pending (with that time) when the wait began."""
    times = [parse_time(at) for key, at in _pending(queue).items() if before.get(key) != at]
    return max(0.0, (min(times) - now).total_seconds()) if times else None


def _git_pull() -> None:
    subprocess.run(["git", "pull", "--ff-only", "-q"], check=False, stdin=subprocess.DEVNULL)


def main(argv=None, sleep=time.sleep, refresh=_git_pull, clock=now_local) -> int:
    parser = argparse.ArgumentParser(description="Sleep until the next pending Instagram post")
    parser.add_argument("--queue", type=Path, default=QUEUE_PATH)
    args = parser.parse_args(argv)
    queue = load_queue(args.queue)
    wait = next_wait(queue, clock())
    if os.environ.get("GITHUB_OUTPUT"):
        write_github_output(Path(os.environ["GITHUB_OUTPUT"]), has_pending=wait is not None, wait=wait or 0)
    if wait is None:
        print("nothing pending on Instagram")
        return 0
    print(f"sleeping {wait} s until the next post", flush=True)
    before = _pending(queue)
    while wait > 0:
        step = min(wait, CHECK_EVERY)
        sleep(step)
        wait -= step
        if wait <= 0:
            break
        refresh()
        sooner = new_due_in(before, load_queue(args.queue), clock())
        if sooner is not None and sooner < wait:
            print(f"a post was queued meanwhile: {round(sooner)} s to go", flush=True)
            wait = sooner
    return 0


if __name__ == "__main__":
    sys.exit(main())

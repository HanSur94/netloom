"""The per-project scheduler of agent turns.

Up to LIMIT turns of one project run at the same time; further ones wait in
the order they came and start when a slot frees. One chat thread runs one turn
at a time: a second turn of a thread waits behind the first. Nothing here is
stored on disk; the chat files keep their format.
"""

import os
import threading

LIMIT = 3                     # running turns per project (fixed, no setting)

_LOCK = threading.Lock()
_RUNNING = {}                 # project -> {channel: job}
_QUEUE = {}                   # project -> [job, ...] in arrival order
_LISTENERS = []               # called with the project on every state change


class _Job:
    def __init__(self, project, channel, fn):
        self.project, self.channel, self.fn = project, channel, fn


def on_change(listener):
    if listener not in _LISTENERS:
        _LISTENERS.append(listener)


def _notify(project):
    for listener in list(_LISTENERS):
        try:
            listener(project)
        except Exception:
            pass


def _key(project_dir):
    return os.path.realpath(project_dir)


def _startable(project):
    """queued jobs that may start now (lock held); they move to running."""
    running, out = _RUNNING.setdefault(project, {}), []
    for job in list(_QUEUE.get(project, ())):
        if len(running) >= LIMIT:
            break
        if job.channel in running:
            continue                              # its thread is still busy
        _QUEUE[project].remove(job)
        running[job.channel] = job
        out.append(job)
    return out


def _run(job):
    try:
        job.fn()
    finally:
        with _LOCK:
            running = _RUNNING.get(job.project, {})
            if running.get(job.channel) is job:
                del running[job.channel]
            following = _startable(job.project)
        _launch(following)
        _notify(job.project)


def _launch(jobs):
    for job in jobs:
        threading.Thread(target=_run, args=(job,), name="netloom-agent", daemon=True).start()


def submit(project_dir, channel, fn):
    """run fn() as a turn of `channel`; returns "running" or "queued"."""
    project = _key(project_dir)
    job = _Job(project, channel, fn)
    with _LOCK:
        _QUEUE.setdefault(project, []).append(job)
        started = _startable(project)
    _launch(started)
    _notify(project)
    return "running" if job in started else "queued"


def states(project_dir):
    """{channel: "running" | "queued"} of the project's busy threads."""
    project = _key(project_dir)
    with _LOCK:
        out = {job.channel: "queued" for job in _QUEUE.get(project, ())}
        out.update({channel: "running" for channel in _RUNNING.get(project, {})})
    return out

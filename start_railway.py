"""Run the FastAPI dashboard and persistent scheduler in one Railway service.

Railway volumes are attached to a single service and do not support replicas.
This launcher supervises exactly one API process and one scheduler process.
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from leadfinder import __version__

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('railway-supervisor')
SHUTDOWN_GRACE_SECONDS = 25


def configure_environment() -> dict[str, str]:
    """Validate secrets and resolve the SQLite file under the volume mount."""
    env = os.environ.copy()
    token = env.get('DASHBOARD_API_TOKEN', '').strip()
    if not token or token.lower().startswith('replace_with_') or len(token) < 32:
        raise RuntimeError(
            'DASHBOARD_API_TOKEN must be set to a private random value of at least 32 characters.'
        )

    mount_path = Path(env.get('RAILWAY_VOLUME_MOUNT_PATH', '/app/data')).expanduser()
    if not mount_path.is_absolute():
        mount_path = (ROOT / mount_path).resolve()
    else:
        mount_path = mount_path.resolve()

    raw_database_path = Path(env.get('DATABASE_PATH', str(mount_path / 'leads.sqlite3'))).expanduser()
    if not raw_database_path.is_absolute():
        raw_database_path = (ROOT / raw_database_path).resolve()
    else:
        raw_database_path = raw_database_path.resolve()

    try:
        raw_database_path.relative_to(mount_path)
    except ValueError as exc:
        raise RuntimeError(
            f'DATABASE_PATH must be inside the Railway volume mount {mount_path}; '
            f'current value resolves to {raw_database_path}.'
        ) from exc

    raw_database_path.parent.mkdir(parents=True, exist_ok=True)
    env['DATABASE_PATH'] = str(raw_database_path)
    env['RAILWAY_VOLUME_MOUNT_PATH'] = str(mount_path)
    return env


def build_commands(port: str) -> dict[str, list[str]]:
    """Return deterministic child commands; one Uvicorn worker is intentional."""
    python = sys.executable
    return {
        'scheduler': [python, '-m', 'leadfinder.scheduler'],
        'api': [
            python, '-m', 'uvicorn', 'leadfinder.app:app',
            '--host', '0.0.0.0', '--port', str(port), '--workers', '1',
        ],
    }


def _stop_children(children: dict[str, subprocess.Popen]) -> None:
    active = [process for process in children.values() if process.poll() is None]
    for process in active:
        try:
            process.terminate()
        except ProcessLookupError:
            pass

    deadline = time.monotonic() + SHUTDOWN_GRACE_SECONDS
    for process in active:
        remaining = max(0.0, deadline - time.monotonic())
        try:
            process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            LOG.warning('Child PID %s did not stop in time; sending kill.', process.pid)
            process.kill()
            process.wait()


def main() -> int:
    logging.basicConfig(
        level=getattr(logging, os.getenv('LOG_LEVEL', 'INFO').upper(), logging.INFO),
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )

    try:
        env = configure_environment()
    except (OSError, RuntimeError, ValueError) as exc:
        LOG.error('Railway startup configuration is invalid: %s', exc)
        return 78

    port = env.get('PORT', '8000').strip()
    if not port.isdigit() or not (1 <= int(port) <= 65535):
        LOG.error('PORT must be a valid TCP port; received %r.', port)
        return 78

    mount_path = env['RAILWAY_VOLUME_MOUNT_PATH']
    database_path = env['DATABASE_PATH']
    LOG.info('Starting Second Pair Editorial Lead Finder %s.', __version__)
    LOG.info('SQLite database path: %s (expected Railway volume mount: %s).', database_path, mount_path)
    LOG.info('Starting the scheduler and a single-worker FastAPI server on port %s.', port)
    if not Path(mount_path).is_mount():
        LOG.warning('The configured data directory is not detected as a mount point. Confirm a Railway Volume is attached at %s; otherwise SQLite data may be ephemeral.', mount_path)
    LOG.warning('Keep this service at one replica; this SQLite deployment is single-instance.')

    stop_event = threading.Event()
    received_signal = {'number': None}

    def request_shutdown(signum, _frame):
        received_signal['number'] = signum
        LOG.info('Received %s; stopping child processes.', signal.Signals(signum).name)
        stop_event.set()

    previous_handlers = {}
    for signum in (signal.SIGTERM, signal.SIGINT):
        previous_handlers[signum] = signal.getsignal(signum)
        signal.signal(signum, request_shutdown)

    children: dict[str, subprocess.Popen] = {}
    exit_code = 0
    try:
        commands = build_commands(port)
        # Start the scheduler first so manual dashboard commands are serviceable
        # as soon as the API begins accepting requests.
        children['scheduler'] = subprocess.Popen(commands['scheduler'], cwd=ROOT, env=env)
        LOG.info('Scheduler process started (PID %s).', children['scheduler'].pid)
        children['api'] = subprocess.Popen(commands['api'], cwd=ROOT, env=env)
        LOG.info('Dashboard/API process started (PID %s).', children['api'].pid)

        while not stop_event.wait(1.0):
            for name, process in children.items():
                child_code = process.poll()
                if child_code is not None:
                    LOG.error('%s process exited unexpectedly with status %s.', name, child_code)
                    exit_code = child_code if child_code != 0 else 1
                    stop_event.set()
                    break
    except OSError:
        LOG.exception('Could not start a required child process.')
        exit_code = 1
    finally:
        _stop_children(children)
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)

    if received_signal['number'] is not None:
        return 0
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())

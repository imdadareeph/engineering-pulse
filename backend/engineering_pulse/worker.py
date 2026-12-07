"""APScheduler process. Sync and access-list resync stay on a schedule."""

from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler

from engineering_pulse.db import session_scope
from engineering_pulse.demo.run import ingest_demo, resync_access
from engineering_pulse.security.keychain import configure_keyring
from engineering_pulse.security.logging import install_redacting_logs
from engineering_pulse.settings import get_settings


def run_scheduled_sync() -> None:
    with session_scope() as session:
        ingest_demo(session)


def run_scheduled_acl_resync() -> None:
    with session_scope() as session:
        resync_access(session)


def build_scheduler() -> BackgroundScheduler:
    settings = get_settings()
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        run_scheduled_sync,
        "interval",
        minutes=settings.sync_interval_minutes,
        id="sync",
        replace_existing=True,
    )
    scheduler.add_job(
        run_scheduled_acl_resync,
        "interval",
        hours=settings.acl_resync_hours,
        id="acl_resync",
        replace_existing=True,
    )
    return scheduler


def main() -> None:
    install_redacting_logs()
    settings = get_settings()
    configure_keyring(settings.keyring_backend)
    scheduler = build_scheduler()
    scheduler.start()
    try:
        import time

        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        scheduler.shutdown()


if __name__ == "__main__":
    main()

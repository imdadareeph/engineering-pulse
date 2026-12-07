"""Log filter that redacts secrets before a record is emitted."""

from __future__ import annotations

import logging

from engineering_pulse.security.redactor import redact_text

_INSTALLED = False


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact_text(rendered)
        record.args = ()
        return True


def install_redacting_logs() -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    redactor = RedactingFilter()
    logging.getLogger().addFilter(redactor)
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=logging.INFO)
    for handler in logging.getLogger().handlers:
        handler.addFilter(redactor)
    _INSTALLED = True

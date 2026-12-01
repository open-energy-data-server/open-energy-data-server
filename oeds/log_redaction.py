# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Removes credentials from log messages.

Some APIs take their key as a query parameter (ENTSO-E: ``securityToken``). Error messages of
``requests`` contain the full URL, so logging an exception would write the key to the log.
"""

import logging
import re

SECRET_PARAMS = re.compile(
    r"(?i)\b(securityToken|token|api_?key|access_token|key)=[^&\s'\"]+"
)


def redact(text: str) -> str:
    return SECRET_PARAMS.sub(r"\1=REDACTED", text)


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = redact(message)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return True


def install(logger: logging.Logger | None = None) -> None:
    """Adds the filter to all handlers of the logger (default: root), so records of every
    module and library pass through it."""
    logger = logger or logging.getLogger()
    for handler in logger.handlers:
        if not any(isinstance(f, RedactSecrets) for f in handler.filters):
            handler.addFilter(RedactSecrets())

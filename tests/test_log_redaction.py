# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import logging

from oeds.log_redaction import RedactSecrets

URL = "https://web-api.tp.entsoe.eu/api?documentType=A73&securityToken=abc-123&periodStart=202406010000"


def test_key_is_removed_from_message_and_traceback(caplog):
    log = logging.getLogger("test_redaction")
    caplog.handler.addFilter(RedactSecrets())
    try:
        raise RuntimeError(f"599 Server Error for url: {URL}")
    except RuntimeError as e:
        log.error("error downloading: %s", e, exc_info=True)
    text = caplog.text
    assert "abc-123" not in text
    assert "securityToken=REDACTED&periodStart=202406010000" in text

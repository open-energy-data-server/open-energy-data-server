# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import pytest
from oeds.crawler import windmodel


class Response:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text
        self.ok = status_code < 400


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (Response(403, "<title>Just a moment...</title>"), "HTTP 403"),
        (Response(200, "<html><body>redesigned</body></html>"), "no turbine list"),
    ],
)
def test_unusable_turbine_list_raises_a_clear_error(response, message, monkeypatch):
    monkeypatch.setattr(windmodel.requests, "get", lambda *a, **k: response)
    with pytest.raises(RuntimeError, match=message):
        windmodel.get_turbines_with_power_curve()


def test_turbine_list_is_read_from_the_select(monkeypatch):
    html = (
        '<select class="chosen-select">'
        '<option value="12">A</option><option value="34">B</option></select>'
    )
    monkeypatch.setattr(windmodel.requests, "get", lambda *a, **k: Response(200, html))
    assert windmodel.get_turbines_with_power_curve() == ["12", "34"]

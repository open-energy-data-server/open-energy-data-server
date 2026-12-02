# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import time

import pandas as pd
import pytest
from oeds.base_crawler import empty_config
from oeds.crawler import opec


class Response:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


class BlockingScraper:
    def __init__(self, calls):
        self.calls = calls

    def get(self, url, **kwargs):
        self.calls.append(url)
        return Response(403, "<html>Attention Required! | Cloudflare</html>")


def test_blocked_download_fails_at_once_and_keeps_the_stored_table(monkeypatch):
    config = empty_config()
    config["db_uri"] = "sqlite://"
    crawler = opec.OpecDownloader("opec", config)
    stored = pd.DataFrame(
        {"usd_per_barrel": [70.0]},
        index=pd.Index([pd.Timestamp("2026-02-23")], name="date"),
    )
    with crawler.engine.begin() as conn:
        stored.to_sql("opec", conn)

    calls = []
    sleeps = []
    monkeypatch.setattr(
        opec.cloudscraper, "create_scraper", lambda: BlockingScraper(calls)
    )
    monkeypatch.setattr(time, "sleep", sleeps.append)

    with pytest.raises(RuntimeError, match="HTTP 403"):
        crawler.crawl_structural(recreate=True)

    # a block does not lift within a retry window, so no retries
    assert len(calls) == 1
    assert sleeps == []
    with crawler.engine.connect() as conn:
        result = pd.read_sql("SELECT * FROM opec", conn)
    assert result["usd_per_barrel"].tolist() == [70.0]

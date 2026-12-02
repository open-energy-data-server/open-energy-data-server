# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import pandas as pd
import pytest
import requests
from oeds.base_crawler import empty_config
from oeds.crawler import (
    eic_mapping,
    fernwaerme_preisuebersicht,
    opec,
    powerplantmatching,
)
from sqlalchemy import text

OPEC_XML = """<?xml version="1.0"?>
<MAIN>
<BasketList data="2026-11-02" val="64.1"/>
<BasketList data="2026-11-03" val="65.2"/>
</MAIN>"""


class Response:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text
        self.content = text.encode()

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


def sqlite_config(tmp_path):
    config = empty_config()
    config["db_uri"] = f"sqlite:///{tmp_path / 'test.db'}"
    return config


def stored(crawler, table):
    with crawler.engine.connect() as conn:
        return conn.execute(text(f"SELECT * FROM {table}")).fetchall()


def test_opec_refresh_keeps_prices_without_exchange_rates(tmp_path, monkeypatch):
    crawler = opec.OpecDownloader("opec", sqlite_config(tmp_path))
    with crawler.engine.begin() as conn:
        pd.DataFrame({"date": ["2026-10-01"], "usd_per_barrel": [60.0]}).to_sql(
            "opec", conn, index=False
        )

    class Scraper:
        def get(self, url, **kwargs):
            assert kwargs.get("timeout")
            return Response(text=OPEC_XML)

    def no_data(ticker, **kwargs):
        columns = pd.MultiIndex.from_product([["Close"], [ticker]])
        return pd.DataFrame(columns=columns, index=pd.DatetimeIndex([]))

    monkeypatch.setattr(opec.cloudscraper, "create_scraper", Scraper)
    monkeypatch.setattr(opec.yf, "download", no_data)

    with pytest.raises(RuntimeError):
        crawler.crawl_structural(recreate=True)
    assert stored(crawler, "opec") == [("2026-10-01", 60.0)]


def test_fernwaerme_refresh_keeps_table_on_http_error(tmp_path, monkeypatch):
    crawler = fernwaerme_preisuebersicht.FWCrawler(
        "fernwaerme_preisuebersicht", sqlite_config(tmp_path)
    )
    with crawler.engine.begin() as conn:
        pd.DataFrame({"Versorger": ["Stadtwerke"]}).to_sql(
            "fernwaerme_preisuebersicht", conn, index=False
        )

    def get(url, **kwargs):
        assert kwargs.get("timeout")
        return Response(
            status_code=503, text="<html><table><tr><th>x</th></tr></table>"
        )

    monkeypatch.setattr(fernwaerme_preisuebersicht.requests, "get", get)

    with pytest.raises(requests.HTTPError):
        crawler.crawl_structural(recreate=True)
    assert stored(crawler, "fernwaerme_preisuebersicht") == [("Stadtwerke",)]


@pytest.mark.parametrize(
    "module, crawler_class, tables",
    [
        (
            powerplantmatching,
            powerplantmatching.PowerplantmatchingCrawler,
            ["powerplants"],
        ),
        (eic_mapping, eic_mapping.EicMappingCrawler, ["eic_codes", "eic_locations"]),
    ],
)
def test_powerplant_refresh_keeps_tables_on_http_error(
    tmp_path, monkeypatch, module, crawler_class, tables
):
    crawler = crawler_class(module.__name__.rsplit(".", 1)[-1], sqlite_config(tmp_path))
    with crawler.engine.begin() as conn:
        for table in tables:
            pd.DataFrame({"eic_code": ["10X-OLD"]}).to_sql(table, conn, index=False)
    monkeypatch.setattr(
        requests, "get", lambda *args, **kwargs: Response(status_code=503)
    )
    with pytest.raises(requests.HTTPError):
        crawler.crawl_structural(recreate=True)
    for table in tables:
        assert stored(crawler, table) == [("10X-OLD",)]

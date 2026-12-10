# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
from datetime import UTC, date, datetime

import pandas as pd
import pytest
from oeds.base_crawler import empty_config
from oeds.crawler import instrat_pl


class Response:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        pass


def test_eu_ets_resumes_from_stored_datetime(monkeypatch):
    config = empty_config()
    config["db_uri"] = "sqlite://"
    crawler = instrat_pl.InstratPlCrawler("test", config)
    stored = pd.DataFrame(
        {"eur_per_tco2": [70.0]}, index=pd.DatetimeIndex(["2024-01-02"], name="date")
    )
    with crawler.engine.begin() as conn:
        stored.to_sql("eu_ets", conn)

    rows = [
        {"date": "2024-01-03T00:00:00Z", "price": 71.0},
        {"date": "2024-01-05T00:00:00Z", "price": 73.0},
    ]
    monkeypatch.setattr(
        instrat_pl.requests,
        "get",
        lambda url, **k: Response(json.dumps(rows if "co2" in url else [])),
    )
    crawler.crawl_from_to(
        datetime(2024, 1, 3, tzinfo=UTC), datetime(2024, 1, 6, tzinfo=UTC)
    )
    with crawler.engine.connect() as conn:
        result = pd.read_sql("SELECT * FROM eu_ets ORDER BY date", conn)
    assert len(result) == 3
    assert result["eur_per_tco2"].tolist() == [70.0, 71.0, 73.0]


def test_days_without_auction_are_not_filled(monkeypatch):
    # no auction on 2024-01-04: the day must not carry the price of 2024-01-05
    crawler = _crawler()
    rows = [
        {"date": "2024-01-03T00:00:00Z", "price": 71.0},
        {"date": "2024-01-05T00:00:00Z", "price": 73.0},
    ]
    _patch_api(monkeypatch, rows, [])
    crawler.crawl_from_to(
        datetime(2024, 1, 3, tzinfo=UTC), datetime(2024, 1, 8, tzinfo=UTC)
    )
    with crawler.engine.connect() as conn:
        result = pd.read_sql("SELECT * FROM eu_ets ORDER BY date", conn)
    assert [d[:10] for d in result["date"]] == ["2024-01-03", "2024-01-05"]
    assert result["eur_per_tco2"].tolist() == [71.0, 73.0]


def _crawler():
    config = empty_config()
    config["db_uri"] = "sqlite://"
    return instrat_pl.InstratPlCrawler("test", config)


def _patch_api(monkeypatch, rows, calls):
    def get(url, **k):
        calls.append(k["params"])
        return Response(json.dumps(rows if "co2" in url else []))

    monkeypatch.setattr(instrat_pl.requests, "get", get)


def test_rerun_does_not_duplicate_rows(monkeypatch):
    crawler = _crawler()
    rows = [{"date": "2024-01-03T00:00:00Z", "price": 71.0}]
    _patch_api(monkeypatch, rows, [])
    begin, end = datetime(2024, 1, 3, tzinfo=UTC), datetime(2024, 1, 4, tzinfo=UTC)
    crawler.crawl_from_to(begin, end)
    crawler.crawl_from_to(begin, end)
    with crawler.engine.connect() as conn:
        assert len(pd.read_sql("SELECT * FROM eu_ets", conn)) == 1


def test_backfill_before_stored_data_is_requested(monkeypatch):
    crawler = _crawler()
    stored = pd.DataFrame(
        {"eur_per_tco2": [70.0]}, index=pd.Index([date(2024, 1, 10)], name="date")
    )
    with crawler.engine.begin() as conn:
        stored.to_sql("eu_ets", conn)
    rows = [{"date": "2024-01-03T00:00:00Z", "price": 71.0}]
    calls = []
    _patch_api(monkeypatch, rows, calls)
    crawler.crawl_from_to(
        datetime(2024, 1, 3, tzinfo=UTC), datetime(2024, 1, 10, tzinfo=UTC)
    )
    assert calls[0]["date_from"].startswith("03-01-2024")
    with crawler.engine.connect() as conn:
        result = pd.read_sql("SELECT * FROM eu_ets ORDER BY date", conn)
    assert len(result) == 2
    assert result["date"].iloc[0].startswith("2024-01-03")


def test_pln_eur_rates_look_back_over_non_trading_days(monkeypatch):
    crawler = _crawler()
    coal = [
        {
            "date": "2024-01-01T00:00:00Z",
            "PSCMI1 PLN per GJ": 10.0,
            "PSCMI1 PLN per t": 100.0,
        }
    ]
    # the ECB quotes PLN per EUR: 4.0 PLN is 0.25 EUR
    ecb_csv = "TIME_PERIOD,OBS_VALUE\n2023-12-29,4.0\n"
    requested = []

    def get(url, **k):
        if url == instrat_pl.ECB_PLN_EUR_URL:
            requested.append(k["params"]["startPeriod"])
            return Response(ecb_csv)
        return Response(json.dumps(coal if "pscmi_1" in url else []))

    monkeypatch.setattr(instrat_pl.requests, "get", get)
    crawler.crawl_from_to(
        datetime(2024, 1, 1, tzinfo=UTC), datetime(2024, 1, 2, tzinfo=UTC)
    )
    assert requested and requested[0] < "2023-12-29"
    with crawler.engine.connect() as conn:
        result = pd.read_sql("SELECT * FROM coal_price", conn)
    assert result["steam_coal_eur_per_gj"].iloc[0] == 2.5


def test_no_request_before_the_source_begins_or_for_stored_days(monkeypatch):
    crawler = _crawler()
    stored = pd.DataFrame(
        {"price_pln_per_mwh": [100.0]},
        index=pd.Index([date(2016, 1, 5)], name="date"),
    )
    with crawler.engine.begin() as conn:
        stored.to_sql("gas_price", conn)
    requested = {}

    def get(url, **k):
        requested.setdefault(url, []).append(k["params"]["date_from"])
        return Response("[]")

    monkeypatch.setattr(instrat_pl.requests, "get", get)
    crawler.crawl_from_to(
        datetime(2015, 1, 1, tzinfo=UTC), datetime(2016, 1, 6, tzinfo=UTC)
    )
    # gas data starts 2016-01-02, although stored data starts later
    assert requested[instrat_pl.GAS_URL] == ["02-01-2016T00:00:00Z"]

    requested.clear()
    crawler.crawl_from_to(
        datetime(2016, 1, 6, tzinfo=UTC), datetime(2016, 1, 6, tzinfo=UTC)
    )
    assert requested == {}


ECB_PLN_CSV = """TIME_PERIOD,OBS_VALUE
2023-12-29,4.3395
2024-01-02,4.3708
"""


def test_pln_prices_are_converted_with_the_ecb_rate(monkeypatch):
    crawler = _crawler()
    gas_rows = [{"date": "2024-01-02T00:00:00Z", "price": 150.13}]

    def get(url, **k):
        if url == instrat_pl.ECB_PLN_EUR_URL:
            assert k["params"]["format"] == "csvdata"
            return Response(ECB_PLN_CSV)
        return Response(json.dumps(gas_rows if "gas_price" in url else []))

    monkeypatch.setattr(instrat_pl.requests, "get", get)
    crawler.crawl_from_to(
        datetime(2024, 1, 2, tzinfo=UTC), datetime(2024, 1, 3, tzinfo=UTC)
    )
    with crawler.engine.connect() as conn:
        gas = pd.read_sql("SELECT * FROM gas_price", conn)
    # 150.13 PLN/MWh at 4.3708 PLN per EUR
    assert gas["price_eur_per_mwh"].tolist() == [pytest.approx(150.13 / 4.3708)]


def test_ecb_without_rates_fails_instead_of_storing_gaps(monkeypatch):
    crawler = _crawler()
    gas_rows = [{"date": "2024-01-02T00:00:00Z", "price": 150.13}]

    def get(url, **k):
        if url == instrat_pl.ECB_PLN_EUR_URL:
            # header only: the window has no rates
            return Response("TIME_PERIOD,OBS_VALUE\n")
        return Response(json.dumps(gas_rows if "gas_price" in url else []))

    monkeypatch.setattr(instrat_pl.requests, "get", get)
    with pytest.raises(ValueError, match="no PLN/EUR rates"):
        crawler.crawl_from_to(
            datetime(2024, 1, 2, tzinfo=UTC), datetime(2024, 1, 3, tzinfo=UTC)
        )
    with crawler.engine.connect() as conn:
        assert not conn.dialect.has_table(conn, "gas_price")


def test_server_errors_are_retried(monkeypatch):
    responses = [Response("", 503), Response("", 502), Response("ok")]
    waits = []
    monkeypatch.setattr(instrat_pl.requests, "get", lambda url, **k: responses.pop(0))
    monkeypatch.setattr(instrat_pl.time, "sleep", waits.append)
    assert instrat_pl.get("https://example.org").text == "ok"
    assert waits == [30, 60]


def test_persistent_server_error_is_returned_after_the_last_retry(monkeypatch):
    monkeypatch.setattr(instrat_pl.requests, "get", lambda url, **k: Response("", 503))
    waits = []
    monkeypatch.setattr(instrat_pl.time, "sleep", waits.append)
    assert instrat_pl.get("https://example.org").status_code == 503
    assert waits == [30, 60, 120]

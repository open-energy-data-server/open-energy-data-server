# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import threading
from datetime import timedelta

import pandas as pd
import pytest
import requests
from entsoe import EntsoePandasClient
from oeds.crawler.entsoe_crawler import (
    EntsoeClient,
    EntsoeCrawler,
    name_unnamed_plants,
    net_generation,
    to_utc,
)


def test_to_utc_reads_naive_as_utc_and_converts_aware():
    assert to_utc(pd.Timestamp("2024-01-01")) == pd.Timestamp("2024-01-01", tz="UTC")
    berlin = pd.Timestamp("2024-07-01 02:00", tz="Europe/Berlin")
    assert str(to_utc(berlin).tz) == "UTC"
    assert to_utc(berlin) == pd.Timestamp("2024-07-01 00:00", tz="UTC")


PLANT_XML = """<GL_MarketDocument>
<TimeSeries>
<mRID>1</mRID>
<quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A01</curveType>
<MktPSRType><psrType>B05</psrType><PowerSystemResources>
<mRID codingScheme="A01">11WD7ELVE2S-E4-9</mRID>
</PowerSystemResources></MktPSRType>
<Period><timeInterval><start>2015-01-27T00:00Z</start><end>2015-01-27T01:00Z</end></timeInterval>
<resolution>PT60M</resolution><Point><position>1</position><quantity>100</quantity></Point></Period>
</TimeSeries>
<TimeSeries>
<mRID>2</mRID>
<quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A01</curveType>
<MktPSRType><psrType>B05</psrType><PowerSystemResources>
<mRID codingScheme="A01">11WD2NIED4KW1--Y</mRID><name>Niederaussem K</name>
</PowerSystemResources></MktPSRType>
<Period><timeInterval><start>2015-01-27T00:00Z</start><end>2015-01-27T01:00Z</end></timeInterval>
<resolution>PT60M</resolution><Point><position>1</position><quantity>200</quantity></Point></Period>
</TimeSeries>
</GL_MarketDocument>"""


def test_unnamed_plants_get_their_eic_as_name():
    xml = name_unnamed_plants(PLANT_XML)
    assert "<name>11WD7ELVE2S-E4-9</name>" in xml
    assert xml.count("<name>") == 2


def test_client_parses_per_plant_data_without_name(monkeypatch):
    client = EntsoeClient(api_key="test")
    monkeypatch.setattr(
        EntsoeClient,
        "_base_request",
        lambda self, params, start, end: type("R", (), {"text": PLANT_XML})(),
    )
    df = client.query_generation_per_plant(
        "DE_AMPRION",
        start=pd.Timestamp("2015-01-27", tz="UTC"),
        end=pd.Timestamp("2015-01-27 01:00", tz="UTC"),
    )
    names = set(df.columns.get_level_values(0))
    assert names == {"11WD7ELVE2S-E4-9", "Niederaussem K"}


def make_crawler(tmp_path):
    from sqlalchemy import create_engine

    crawler = EntsoeCrawler.__new__(EntsoeCrawler)
    crawler.engine = create_engine(f"sqlite:///{tmp_path / 'entsoe.db'}")
    crawler._db_lock = threading.Lock()
    crawler.create_state_table()
    return crawler


def test_find_gaps_reports_missing_days_between_first_and_last_day(tmp_path):
    crawler = make_crawler(tmp_path)
    days = ["2024-01-01", "2024-01-02", "2024-01-05", "2024-01-06", "2024-01-08"]
    data = pd.DataFrame(
        {"value": 1.0, "country": "NL"}, index=pd.DatetimeIndex(days, name="index")
    )
    data.to_sql("query_load", crawler.engine, if_exists="append")
    assert crawler.find_gaps("query_load") == [
        (
            "NL",
            pd.Timestamp("2024-01-03", tz="UTC"),
            pd.Timestamp("2024-01-05", tz="UTC"),
        ),
        (
            "NL",
            pd.Timestamp("2024-01-07", tz="UTC"),
            pd.Timestamp("2024-01-08", tz="UTC"),
        ),
    ]


def test_crawl_ranges_start_before_the_crawl_state_but_state_never_moves_back(tmp_path):
    crawler = make_crawler(tmp_path)
    until = pd.Timestamp("2024-06-10", tz="UTC")
    crawler.set_crawled_until("query_load", "NL", until)
    ranges, update_state = crawler.crawl_ranges("query_load", ["NL"])
    assert update_state
    assert ranges["NL"][0] == until - crawler.REVISION_WINDOW
    assert crawler.REVISION_WINDOW >= timedelta(days=2)
    ranges, _ = crawler.crawl_ranges("query_load", ["NL"], revision=timedelta(0))
    assert ranges["NL"][0] == until


def http_599(self, request, **kwargs):
    response = requests.Response()
    response.status_code = 599
    response.url = request.url
    response.request = request
    return response


def connection_refused(self, request, **kwargs):
    raise requests.ConnectionError(f"Max retries exceeded with url: {request.url}")


@pytest.mark.parametrize(
    ("send", "error"),
    [(http_599, requests.HTTPError), (connection_refused, requests.ConnectionError)],
)
def test_failed_request_does_not_expose_api_key(monkeypatch, send, error):
    # the crawler logs request errors, so they must not carry the securityToken
    monkeypatch.setattr(requests.Session, "send", send)
    client = EntsoePandasClient(api_key="secret-key-123", retry_count=1, retry_delay=0)
    start = pd.Timestamp("2024-06-01", tz="Europe/Berlin")
    with pytest.raises(error) as raised:
        client.query_load("DE_LU", start=start, end=start + pd.Timedelta(hours=1))
    assert "secret-key-123" not in str(raised.value)
    assert "securityToken" in str(raised.value)


def plant_series(mrid, name, resolution, start, quantities):
    points = "".join(
        f"<Point><position>{i}</position><quantity>{q}</quantity></Point>"
        for i, q in enumerate(quantities, 1)
    )
    end = start + pd.Timedelta(hours=1)
    return f"""<TimeSeries><mRID>{mrid}</mRID>
<quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A01</curveType>
<MktPSRType><psrType>B02</psrType><PowerSystemResources>
<mRID codingScheme="A01">EIC{mrid}</mRID><name>{name}</name>
</PowerSystemResources></MktPSRType>
<Period><timeInterval><start>{start:%Y-%m-%dT%H:%MZ}</start><end>{end:%Y-%m-%dT%H:%MZ}</end></timeInterval>
<resolution>{resolution}</resolution>{points}</Period></TimeSeries>"""


def test_hourly_plants_get_no_zero_rows_next_to_15_min_plants(tmp_path, monkeypatch):
    def response(self, params, start, end):
        xml = (
            "<GL_MarketDocument>"
            + plant_series(1, "Quarter Unit", "PT15M", start, [10, 20, 30, 40])
            + plant_series(2, "Hourly Unit", "PT60M", start, [581])
            + "</GL_MarketDocument>"
        )
        return type("R", (), {"text": xml})()

    monkeypatch.setattr(EntsoeClient, "_base_request", response)
    crawler = make_crawler(tmp_path)
    crawler.client = EntsoeClient(api_key="test")
    crawler.workers = 1
    crawler.download_entsoe_plant_data(
        ["DE_AMPRION"],
        pd.Timestamp("2024-06-01", tz="UTC"),
        pd.Timestamp("2024-06-03", tz="UTC"),
    )

    data = pd.read_sql("select * from query_per_plant", crawler.engine)
    hourly = data[data["name"] == "Hourly Unit"]
    assert hourly["value"].tolist() == [581.0, 581.0]
    assert len(data[data["name"] == "Quarter Unit"]) == 8
    assert set(data.columns) == {"index", "name", "type", "value", "country"}


@pytest.mark.parametrize("status", [401, 403])
def test_rejected_token_is_not_retried(monkeypatch, status):
    calls = []

    def proc(*args, start, end):
        calls.append(start)
        response = requests.Response()
        response.status_code = status
        raise requests.HTTPError(response=response)

    monkeypatch.setattr("time.sleep", lambda seconds: None)
    crawler = object.__new__(EntsoeCrawler)
    with pytest.raises(requests.HTTPError):
        crawler.query_with_retries(proc, "DE_LU", start=1, end=2)
    assert len(calls) == 1


def test_net_generation_nets_consumption_and_keeps_gaps_as_nan():
    index = pd.date_range("2024-06-01", periods=3, freq="h", tz="UTC")
    data = pd.DataFrame(
        {
            ("Fossil Hard coal", "Actual Aggregated"): [100.0, 110.0, 120.0],
            ("Hydro Pumped Storage", "Actual Aggregated"): [50.0, None, None],
            ("Hydro Pumped Storage", "Actual Consumption"): [20.0, 30.0, 40.0],
        },
        index=index,
    )
    data.columns = pd.MultiIndex.from_tuples(data.columns)
    net = net_generation(data)
    assert net["Fossil Hard coal"].tolist() == [100.0, 110.0, 120.0]
    pumped = net["Hydro Pumped Storage"]
    assert pumped.iloc[0] == 30.0
    # no aggregated value: a gap, not 0 and not minus the consumption
    assert pumped.iloc[1:].isna().all()


def generation_xml(series):
    """series: (psr type, "agg" or "cons", quantities) starting at 2024-06-01 00:00 UTC"""
    timeseries = []
    for psr, kind, quantities in series:
        points = "".join(
            f"<Point><position>{i}</position><quantity>{q}</quantity></Point>"
            for i, q in enumerate(quantities, 1)
        )
        zone = "outBiddingZone" if kind == "cons" else "inBiddingZone"
        timeseries.append(
            f"""<TimeSeries><mRID>1</mRID><{zone}_Domain.mRID>10YPL-AREA-----S</{zone}_Domain.mRID>
<quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A01</curveType>
<MktPSRType><psrType>{psr}</psrType></MktPSRType>
<Period><timeInterval><start>2024-06-01T00:00Z</start><end>2024-06-01T03:00Z</end></timeInterval>
<resolution>PT60M</resolution>{points}</Period></TimeSeries>"""
        )
    return "<GL_MarketDocument>" + "".join(timeseries) + "</GL_MarketDocument>"


def test_generation_gaps_are_stored_as_null_not_zero(tmp_path, monkeypatch):
    xml = generation_xml(
        [
            ("B05", "agg", [100, 110, 120]),
            # aggregated only for the first hour, consumption for all three
            ("B10", "agg", [50]),
            ("B10", "cons", [20, 30, 40]),
        ]
    )
    monkeypatch.setattr(
        EntsoeClient,
        "_base_request",
        lambda self, params, start, end: type("R", (), {"text": xml})(),
    )
    crawler = make_crawler(tmp_path)
    crawler.client = EntsoeClient(api_key="test")
    assert crawler.fetch_and_write_entsoe_df_to_db(
        "PL",
        crawler.client.query_generation,
        pd.Timestamp("2024-06-01", tz="UTC"),
        pd.Timestamp("2024-06-01 03:00", tz="UTC"),
    )
    data = pd.read_sql(
        'select * from query_generation order by "index"', crawler.engine
    )
    assert data["fossil_hard_coal"].tolist() == [100.0, 110.0, 120.0]
    assert data["hydro_pumped_storage"].iloc[0] == 30.0
    assert data["hydro_pumped_storage"].iloc[1:].isna().all()


def test_net_generation_of_consumption_only_type_is_negative_consumption():
    # a type that reports only consumption (e.g. charging) is not a gap:
    # entsoe-py's nett gives minus the consumption, and so does net_generation
    index = pd.date_range("2024-06-01", periods=2, freq="h", tz="UTC")
    data = pd.DataFrame(
        {
            ("Hydro Pumped Storage", "Actual Consumption"): [20.0, 30.0],
            ("Fossil Hard coal", "Actual Aggregated"): [100.0, 110.0],
        },
        index=index,
    )
    data.columns = pd.MultiIndex.from_tuples(data.columns)
    net = net_generation(data)
    assert net["Hydro Pumped Storage"].tolist() == [-20.0, -30.0]

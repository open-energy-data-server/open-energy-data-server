# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import gzip
from datetime import date

import pandas as pd
import pytest
import requests
from oeds.base_crawler import empty_config
from oeds.crawler import crawlers, eurostat_crawler
from oeds.crawler.eurostat_crawler import EurostatCrawler, parse_tsv, period_start
from sqlalchemy import text


def database_config():
    config = empty_config()
    config["db_uri"] = "sqlite://"
    return config


SAMPLE = (
    "freq,siec,unit,geo\\TIME_PERIOD\t2023-S1 \t2023-S2 \t2024-S1 \n"
    "S,E7000,KWH,AT\t0.2411 \t: \t0.2511 e\n"
    "S,E7000,KWH,DE\t0.3 p\t0.31 \t: \n"
    "S,E7000,KWH,FR\t: \t: \t: \n"
)


def test_period_start():
    assert period_start("2023") == pd.Timestamp("2023-01-01")
    assert period_start("2023-S2") == pd.Timestamp("2023-07-01")
    assert period_start("2023-Q3") == pd.Timestamp("2023-07-01")
    assert period_start("2023-05") == pd.Timestamp("2023-05-01")
    assert period_start("2023-05-17") == pd.Timestamp("2023-05-17")
    with pytest.raises(ValueError):
        period_start("foo")


def test_parse_tsv():
    df = parse_tsv(SAMPLE)
    assert list(df.columns) == [
        "freq",
        "siec",
        "unit",
        "geo",
        "time_period",
        "period_start",
        "value",
        "flag",
    ]
    assert len(df) == 4
    row = df[(df.geo == "AT") & (df.time_period == "2024-S1")].iloc[0]
    assert row.value == pytest.approx(0.2511)
    assert row.flag == "e"
    assert row.period_start == date(2024, 1, 1)
    de = df[(df.geo == "DE") & (df.time_period == "2023-S1")].iloc[0]
    assert de.flag == "p"
    assert df[df.time_period == "2023-S2"].period_start.iloc[0] == date(2023, 7, 1)
    assert (df[(df.geo == "AT") & (df.time_period == "2023-S1")].flag == "").all()


def test_parse_tsv_geo_filter():
    df = parse_tsv(SAMPLE, geo={"DE"})
    assert set(df.geo) == {"DE"}
    assert len(df) == 2


def test_registered():
    assert crawlers["eurostat"] is EurostatCrawler


def test_crawl_structural_writes_tables(monkeypatch, tmp_path):
    config = empty_config()
    config["db_uri"] = f"sqlite:///{tmp_path}/eurostat.db"
    config["eurostat_datasets"] = "nrg_pc_204,nrg_pc_202"
    config["eurostat_geo"] = ["AT"]

    class Response:
        content = gzip.compress(SAMPLE.encode())

        def raise_for_status(self):
            pass

    urls = []

    def fake_get(url, timeout):
        urls.append(url)
        return Response()

    monkeypatch.setattr(eurostat_crawler.requests, "get", fake_get)
    crawler = EurostatCrawler("eurostat", config)
    assert crawler.datasets == ["nrg_pc_204", "nrg_pc_202"]
    assert not crawler.structure_exists()
    crawler.crawl_structural()
    assert len(urls) == 2 and "nrg_pc_204" in urls[0]
    df = pd.read_sql("select * from nrg_pc_202", crawler.engine)
    assert set(df.geo) == {"AT"} and len(df) == 2
    assert crawler.structure_exists()
    crawler.crawl_structural()
    assert len(urls) == 2
    crawler.crawl_structural(recreate=True)
    assert len(urls) == 4


def test_parse_block_reports_dimension_mismatch():
    wide = pd.DataFrame(
        {
            "freq,siec,unit,geo\\TIME_PERIOD": ["S,E7000,KWH,AT,extra"],
            "2023": ["1"],
        }
    )
    with pytest.raises(ValueError, match="expected 4 dimensions"):
        eurostat_crawler.parse_block(wide)


def test_iter_tsv_makes_the_same_rows_as_parse_tsv():
    blocks = list(eurostat_crawler.iter_tsv(SAMPLE, block_rows=1))
    assert len(blocks) == 3
    filled = [b for b in blocks if len(b)]
    by_source_row = pd.concat(filled, ignore_index=True)
    # the blocks keep the source order, a single melt groups by period: same rows, other order
    order = ["geo", "time_period"]
    assert by_source_row.sort_values(order, ignore_index=True).equals(
        parse_tsv(SAMPLE).sort_values(order, ignore_index=True)
    )


def test_download_dataset_retries_server_errors(monkeypatch):
    calls = []

    class Response:
        content = gzip.compress(SAMPLE.encode())

        def raise_for_status(self):
            pass

    def fake_get(url, timeout):
        calls.append(url)
        if len(calls) == 1:
            raise requests.ConnectionError("503 from Eurostat")
        return Response()

    slept = []
    monkeypatch.setattr(eurostat_crawler.requests, "get", fake_get)
    monkeypatch.setattr(eurostat_crawler.time, "sleep", slept.append)
    crawler = EurostatCrawler("eurostat", database_config())
    assert len(crawler.download_dataset("nrg_bal_c")) > 0
    assert len(calls) == 2 and slept == [30]


def test_download_dataset_does_not_retry_missing_dataset(monkeypatch):
    class Response:
        content = b""

        def raise_for_status(self):
            gone = requests.Response()
            gone.status_code = 404
            raise requests.HTTPError("404", response=gone)

    calls = []
    monkeypatch.setattr(
        eurostat_crawler.requests,
        "get",
        lambda url, timeout: calls.append(url) or Response(),
    )
    crawler = EurostatCrawler("eurostat", database_config())
    with pytest.raises(requests.HTTPError):
        crawler.download_dataset("nrg_gone")
    assert len(calls) == 1


def test_partial_run_leaves_no_marker_and_raises(monkeypatch, tmp_path):
    config = empty_config()
    config["db_uri"] = f"sqlite:///{tmp_path}/partial.db"
    config["eurostat_datasets"] = "nrg_pc_204,nrg_pc_202"

    class Response:
        content = gzip.compress(SAMPLE.encode())

        def raise_for_status(self):
            pass

    def fake_get(url, timeout):
        if "nrg_pc_202" in url:
            raise requests.ConnectionError("down")
        return Response()

    monkeypatch.setattr(eurostat_crawler.requests, "get", fake_get)
    monkeypatch.setattr(eurostat_crawler.time, "sleep", lambda seconds: None)
    crawler = EurostatCrawler("eurostat", config)
    with pytest.raises(RuntimeError, match="1 datasets failed"):
        crawler.crawl_structural()
    assert len(pd.read_sql("select * from nrg_pc_204", crawler.engine)) == 4
    assert not crawler.structure_exists()


def test_only_failed_datasets_are_downloaded_again(monkeypatch, tmp_path):
    config = empty_config()
    config["db_uri"] = f"sqlite:///{tmp_path}/retry.db"
    config["eurostat_datasets"] = "nrg_pc_204,nrg_pc_202"

    class Response:
        content = gzip.compress(SAMPLE.encode())

        def raise_for_status(self):
            pass

    down = {"nrg_pc_202"}
    urls = []

    def fake_get(url, timeout):
        urls.append(url)
        if any(code in url for code in down):
            raise requests.HTTPError(
                "404", response=type("R", (), {"status_code": 404})()
            )
        return Response()

    monkeypatch.setattr(eurostat_crawler.requests, "get", fake_get)
    crawler = EurostatCrawler("eurostat", config)
    with pytest.raises(RuntimeError, match="nrg_pc_202"):
        crawler.crawl_structural()
    assert crawler.crawled_datasets() == {"nrg_pc_204"}
    urls.clear()
    down.clear()
    crawler.crawl_structural()
    assert len(urls) == 1 and "nrg_pc_202" in urls[0]
    assert crawler.structure_exists()

    # a forced refresh that fails takes the old marker away, so the next run retries
    down.add("nrg_pc_204")
    with pytest.raises(RuntimeError, match="nrg_pc_204"):
        crawler.crawl_structural(recreate=True)
    assert crawler.crawled_datasets() == {"nrg_pc_202"}
    urls.clear()
    down.clear()
    crawler.crawl_structural()
    assert len(urls) == 1 and "nrg_pc_204" in urls[0]


def test_recrawl_keeps_the_table_and_its_views(monkeypatch, tmp_path):
    config = empty_config()
    config["db_uri"] = f"sqlite:///{tmp_path}/views.db"
    config["eurostat_datasets"] = "nrg_pc_204"

    class Response:
        content = gzip.compress(SAMPLE.encode())

        def raise_for_status(self):
            pass

    monkeypatch.setattr(
        eurostat_crawler.requests, "get", lambda url, timeout: Response()
    )
    crawler = EurostatCrawler("eurostat", config)
    crawler.crawl_structural()
    with crawler.engine.begin() as conn:
        conn.execute(
            text("CREATE VIEW at_only AS SELECT * FROM nrg_pc_204 WHERE geo = 'AT'")
        )
    crawler.crawl_structural(recreate=True)
    assert len(pd.read_sql("select * from nrg_pc_204", crawler.engine)) == 4
    assert len(pd.read_sql("select * from at_only", crawler.engine)) == 2

    def down(url, timeout):
        raise requests.HTTPError("404", response=type("R", (), {"status_code": 404})())

    monkeypatch.setattr(eurostat_crawler.requests, "get", down)
    with pytest.raises(RuntimeError, match="nrg_pc_204"):
        crawler.crawl_structural(recreate=True)
    assert len(pd.read_sql("select * from nrg_pc_204", crawler.engine)) == 4

    crawler.geo = {"XX"}
    monkeypatch.setattr(
        eurostat_crawler.requests, "get", lambda url, timeout: Response()
    )
    with pytest.raises(RuntimeError, match="nrg_pc_204"):
        crawler.crawl_structural(recreate=True)
    assert len(pd.read_sql("select * from nrg_pc_204", crawler.engine)) == 4


def test_series_key_on_postgres(monkeypatch):
    """The primary key is added once, a reload keeps it and the views on the table."""
    import os

    import psycopg

    db_uri = os.getenv(
        "OEDS_TEST_DB_URI", "postgresql://opendata:opendata@127.0.0.1:6432/opendata"
    )
    try:
        psycopg.connect(db_uri, connect_timeout=2).close()
    except Exception:
        pytest.skip(f"Postgres not reachable at {db_uri}")

    class Response:
        content = gzip.compress(SAMPLE.encode())

        def raise_for_status(self):
            pass

    monkeypatch.setattr(
        eurostat_crawler.requests, "get", lambda url, timeout: Response()
    )
    config = empty_config()
    config["db_uri"] = db_uri
    config["eurostat_datasets"] = "nrg_pc_204"
    crawler = EurostatCrawler("eurostat_test", config)
    try:
        assert crawler.write_dataset("nrg_pc_204") == 4
        with crawler.engine.begin() as conn:
            conn.execute(text("CREATE VIEW at_only AS SELECT * FROM nrg_pc_204"))
        assert crawler.write_dataset("nrg_pc_204") == 4
        with crawler.engine.connect() as conn:
            key = conn.execute(
                text(
                    "SELECT count(*) FROM pg_constraint WHERE contype = 'p' "
                    "AND conrelid = 'eurostat_test.nrg_pc_204'::regclass"
                )
            ).scalar()
            rows = conn.execute(text("SELECT count(*) FROM at_only")).scalar()
        assert key == 1 and rows == 4
    finally:
        with crawler.engine.begin() as conn:
            conn.execute(text("DROP SCHEMA eurostat_test CASCADE"))

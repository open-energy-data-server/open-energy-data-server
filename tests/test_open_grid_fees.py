# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import pandas as pd
from oeds.base_crawler import empty_config
from oeds.crawler import open_grid_fees
from sqlalchemy import create_engine

FILES = {
    "grid_fees": "operator_mastr_number,operator_name,year,carrier,customer_group,"
    "voltage_level,voltage_level_name,component,utilisation,unit,value,source_sha256\n"
    "SNB1,Netz A,2026,electricity,slp,7,NS,base_price,,EUR/a,60.0,abc\n",
    "price_sheets": "operator_mastr_number,operator_name,year,carrier,url,sha256,"
    "fetched_at,fetch_error,rlm_levels,slp,modules_14a,read_error\n"
    "SNB1,Netz A,2026,electricity,https://a.de/2026.pdf,abc,"
    "2026-12-09T19:41:42+00:00,,5,1,1+2,\n",
    "coverage": "year,carrier,customer_group,operators,zip_codes,zip_code_share\n"
    "2026,electricity,slp,1,1,1.0\n",
    "operators": "operator_mastr_number,name,bdew_code,website,postal_code,city,units,"
    "zip_codes,main_zip_codes,main_zip_code_share\n"
    "SNB1,Netz A,9900001000001,https://a.de,01067,Dresden,10,1,1,1.0\n",
    "postcode_operators": "zip_code,operator_mastr_number,units,share,main_operator\n"
    "01067,SNB1,10,1.0,1\n",
}


def test_crawler_loads_the_files_without_time_windows(tmp_path):
    for name, content in FILES.items():
        (tmp_path / f"{name}.csv").write_text(content)
    config = empty_config()
    config["db_uri"] = f"sqlite:///{tmp_path / 'test.db'}"
    config["open_grid_fees_data"] = str(tmp_path)
    open_grid_fees.OpenGridFeesCrawler("open_grid_fees", config).crawl_structural()

    engine = create_engine(config["db_uri"])
    operators = pd.read_sql("select * from operators", engine)
    postcodes = pd.read_sql("select * from postcode_operators", engine)
    windows = pd.read_sql("select * from time_windows", engine)
    assert operators.postal_code[0] == "01067"
    assert operators.bdew_code[0] == "9900001000001"
    assert postcodes.zip_code[0] == "01067"
    assert windows.empty and "end" in windows.columns


class Response:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def test_the_latest_release_on_zenodo_is_read(monkeypatch):
    calls = []

    def get(url, timeout):
        calls.append(url)
        files = [
            {"key": f"{name}.csv", "links": {"self": f"https://z/{name}.csv/content"}}
            for name in ("grid_fees", "price_sheets", "coverage", "operators")
            + ("postcode_operators", "time_windows")
        ]
        body = {"doi": "10.5281/zenodo.6", "metadata": {"version": "0.2.0"}}
        return Response(body | {"files": files})

    monkeypatch.setattr(open_grid_fees.requests, "get", get)
    where, source = open_grid_fees.locations({"open_grid_fees_zenodo": 5})
    assert calls == [f"{open_grid_fees.ZENODO_RECORDS}/5/versions/latest"]
    assert where["grid_fees"] == "https://z/grid_fees.csv/content"
    assert source == "https://doi.org/10.5281/zenodo.6"


def test_a_configured_location_wins_over_zenodo(monkeypatch):
    monkeypatch.setattr(open_grid_fees, "ZENODO_CONCEPT_ID", "5")
    where, source = open_grid_fees.locations({"open_grid_fees_data": "/data/"})
    assert where["coverage"] == "/data/coverage.csv"
    assert source == "/data"

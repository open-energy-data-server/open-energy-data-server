# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import io
import zipfile

import pandas as pd
import pytest
from oeds.base_crawler import empty_config
from oeds.crawler import jrc_idees


def sqlite_config():
    config = empty_config()
    config["db_uri"] = "sqlite://"
    return config


def test_jrc_failed_file_prevents_complete_marker(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("JRC-IDEES_Industry_DE.xlsx", b"not an excel file")

    class Response:
        content = buf.getvalue()

        def raise_for_status(self):
            pass

    monkeypatch.setattr(jrc_idees.requests, "get", lambda *a, **k: Response())
    crawler = jrc_idees.JrcIdeesCrawler("test", sqlite_config())
    with pytest.raises(RuntimeError):
        crawler.crawl_structural()
    assert not crawler.structure_exists()


def excel_file(rows):
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, sheet_name="RES_hhdet_eff", index=False)
    return buf.getvalue()


def test_jrc_values_are_numeric_in_every_country(monkeypatch):
    # the unit column turns every transposed column into object dtype
    header = {"Indicator": "Space heating", "Unit": "ratio"}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "AT/JRC-IDEES-2021_Residential_AT.xlsx",
            excel_file([{**header, 2000: 0.5, 2001: 0.6}]),
        )
        z.writestr(
            "BE/JRC-IDEES-2021_Residential_BE.xlsx",
            excel_file([{**header, 2000: "<=2000", 2001: 0.7}]),
        )

    class Response:
        content = buf.getvalue()

        def raise_for_status(self):
            pass

    monkeypatch.setattr(jrc_idees.requests, "get", lambda *a, **k: Response())
    crawler = jrc_idees.JrcIdeesCrawler("test", sqlite_config())
    crawler.download_jrc_dataset()

    with crawler.engine.connect() as conn:
        types = conn.exec_driver_sql(
            'SELECT zone, typeof("Space heating") FROM residential_res_hhdet_eff'
        ).fetchall()
    assert sorted(types) == [
        ("AT", "real"),
        ("AT", "real"),
        ("BE", "null"),
        ("BE", "real"),
    ]

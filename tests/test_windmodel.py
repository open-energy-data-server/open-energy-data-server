# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import pandas as pd
from oeds.base_crawler import empty_config
from oeds.crawler import windmodel


def library_row(turbine_type, **values):
    # the OEP returns the curves as text and missing values as None
    row = {key: None for key in windmodel.TURBINE_COLUMNS}
    for speeds_key, values_key, _ in windmodel.CURVES.values():
        row[speeds_key] = row[values_key] = None
    row.update(
        turbine_type=turbine_type,
        manufacturer="Enercon",
        nominal_power=4200,
        rotor_diameter="141",
        hub_height=" 99; 129",
    )
    row.update(values)
    return row


ROWS = [
    library_row(
        "E-141/4200",
        power_curve_wind_speeds="[3.0, 4.0, 5.0]",
        power_curve_values="[0.0, 104.0, 260.0]",
        power_coefficient_curve_wind_speeds="[3.0, 4.0]",
        power_coefficient_curve_values="[0.29, 0.4]",
    ),
    # a broken curve of the library: two lists joined into one string
    library_row(
        "V117/3300",
        thrust_coefficient_curve_wind_speeds="[3.0, 3.5[3.0, 3.5]",
        thrust_coefficient_curve_values="[0.8, 0.8]",
    ),
]


def test_library_is_split_into_turbines_and_curves():
    tables = windmodel.parse_library(ROWS)

    turbines = tables["turbines"].set_index("turbine_type")
    assert turbines.loc["E-141/4200", "nominal_power_kw"] == 4200
    assert turbines.loc["E-141/4200", "rotor_diameter_m"] == 141
    assert turbines.loc["E-141/4200", "hub_heights_m"] == "99; 129"
    assert turbines["has_power_curve"].to_dict() == {
        "E-141/4200": True,
        "V117/3300": False,
    }

    power = tables["power_curves"]
    assert power["turbine_type"].unique().tolist() == ["E-141/4200"]
    assert power["wind_speed"].tolist() == [3.0, 4.0, 5.0]
    assert power["power_kw"].tolist() == [0.0, 104.0, 260.0]
    assert tables["power_coefficient_curves"]["power_coefficient"].tolist() == [
        0.29,
        0.4,
    ]


def test_malformed_curve_is_skipped(caplog):
    tables = windmodel.parse_library(ROWS)
    assert tables["thrust_coefficient_curves"].empty
    assert not tables["turbines"]["has_thrust_coefficient_curve"].any()
    assert "skipping malformed thrust_coefficient_curve_values of V117/3300" in (
        caplog.text
    )


def test_crawler_writes_the_tables_once(monkeypatch):
    downloads = []

    def download():
        downloads.append(1)
        return ROWS

    monkeypatch.setattr(windmodel, "download_library", download)
    config = empty_config()
    config["db_uri"] = "sqlite://"
    crawler = windmodel.WindTurbineCrawler("windmodel", config)

    crawler.crawl_structural()
    crawler.crawl_structural()

    assert len(downloads) == 1
    with crawler.engine.connect() as conn:
        power = pd.read_sql("SELECT * FROM power_curves", conn)
        turbines = pd.read_sql("SELECT * FROM turbines", conn)
    assert len(power) == 3
    assert len(turbines) == 2

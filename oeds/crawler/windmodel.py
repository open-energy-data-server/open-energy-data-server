# SPDX-FileCopyrightText: Florian Maurer, Christian Rieke, OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Wind turbine library of the Open Energy Platform, the one windpowerlib uses:
https://openenergyplatform.org/dataedit/view/supply/wind_turbine_library

turbines:                  one row per turbine type (nominal power, rotor, hub heights)
power_curves:              power in kW per wind speed in m/s
power_coefficient_curves:  power coefficient (cp) per wind speed in m/s
thrust_coefficient_curves: thrust coefficient (ct) per wind speed in m/s

The curves are the points of the specification sheets, without interpolation.
License: ODbL-1.0, © Reiner Lemoine Institut.
"""

import json
import logging

import pandas as pd
import requests
from sqlalchemy import text

from oeds.base_crawler import DEFAULT_CONFIG_LOCATION, DownloadOnceCrawler, load_config

log = logging.getLogger("windmodel")
log.setLevel(logging.INFO)

metadata_info = {
    "schema_name": "windmodel",
    "data_source": "https://openenergyplatform.org/dataedit/view/supply/wind_turbine_library",
    "license": "https://opendatacommons.org/licenses/odbl/1-0/ (© Reiner Lemoine Institut)",
    "description": "Wind turbine library. Specifications, power curves and power "
    "and thrust coefficient curves by turbine type.",
    "contact": "",
}

LIBRARY_URL = "https://openenergyplatform.org/api/v0/schema/supply/tables/wind_turbine_library/rows/"

TURBINE_COLUMNS = {
    "turbine_type": "turbine_type",
    "manufacturer": "manufacturer",
    "name": "name",
    "nominal_power": "nominal_power_kw",
    "rotor_diameter": "rotor_diameter_m",
    "rotor_area": "rotor_area_m2",
    # several heights as text, e.g. "99; 129; 135"
    "hub_height": "hub_heights_m",
    "max_speed_drive": "max_rotor_speed_rpm",
    "wind_class_iec": "wind_class_iec",
    "wind_zone_dibt": "wind_zone_dibt",
    "source": "source",
}
NUMERIC_COLUMNS = [
    "nominal_power_kw",
    "rotor_diameter_m",
    "rotor_area_m2",
    "max_rotor_speed_rpm",
]

# table: (column of the wind speeds, column of the values, name of the value column)
CURVES = {
    "power_curves": (
        "power_curve_wind_speeds",
        "power_curve_values",
        "power_kw",
    ),
    "power_coefficient_curves": (
        "power_coefficient_curve_wind_speeds",
        "power_coefficient_curve_values",
        "power_coefficient",
    ),
    "thrust_coefficient_curves": (
        "thrust_coefficient_curve_wind_speeds",
        "thrust_coefficient_curve_values",
        "thrust_coefficient",
    ),
}


def parse_list(value) -> list | None:
    """The OEP returns the curves as text, e.g. "[3.0, 3.5]"."""
    if not isinstance(value, str):
        return None
    try:
        values = json.loads(value)
    except json.JSONDecodeError:
        return None
    return values if isinstance(values, list) else None


def parse_curve(row: dict, speeds_key: str, values_key: str, column: str):
    if row.get(speeds_key) is None and row.get(values_key) is None:
        return None
    speeds, values = parse_list(row.get(speeds_key)), parse_list(row.get(values_key))
    if speeds is None or values is None or len(speeds) != len(values):
        log.warning("skipping malformed %s of %s", values_key, row["turbine_type"])
        return None
    curve = pd.DataFrame({"wind_speed": speeds, column: values}, dtype=float)
    curve.insert(0, "turbine_type", row["turbine_type"])
    return curve


def parse_library(rows: list[dict]) -> dict[str, pd.DataFrame]:
    turbines = pd.DataFrame(rows)[list(TURBINE_COLUMNS)].rename(columns=TURBINE_COLUMNS)
    turbines = turbines.map(lambda v: v.strip() if isinstance(v, str) else v)
    for column in NUMERIC_COLUMNS:
        turbines[column] = pd.to_numeric(turbines[column], errors="coerce")

    tables = {"turbines": turbines}
    for table, (speeds_key, values_key, column) in CURVES.items():
        curves = [parse_curve(row, speeds_key, values_key, column) for row in rows]
        curves = [curve for curve in curves if curve is not None]
        if curves:
            tables[table] = pd.concat(curves, ignore_index=True)
        else:
            tables[table] = pd.DataFrame(columns=["turbine_type", "wind_speed", column])
        # e.g. has_power_curve
        turbines[f"has_{table[:-1]}"] = turbines["turbine_type"].isin(
            tables[table]["turbine_type"]
        )
    return tables


def download_library() -> list[dict]:
    response = requests.get(LIBRARY_URL, timeout=120)
    response.raise_for_status()
    return response.json()


class WindTurbineCrawler(DownloadOnceCrawler):
    def structure_exists(self) -> bool:
        try:
            query = text("SELECT 1 from power_curves limit 1")
            with self.engine.connect() as conn:
                return conn.execute(query).scalar() == 1
        except Exception:
            return False

    def crawl_structural(self, recreate: bool = False):
        if not self.structure_exists() or recreate:
            log.info("Downloading the wind turbine library")
            tables = parse_library(download_library())
            with self.engine.begin() as conn:
                for table, df in tables.items():
                    df.to_sql(table, conn, if_exists="replace", index=False)
            turbines = tables["turbines"]
            log.info(
                "Wrote %i turbine types, %i with power curve",
                len(turbines),
                turbines["has_power_curve"].sum(),
            )
        if self.engine.url.drivername.startswith("postgresql"):
            self.set_metadata(metadata_info)


if __name__ == "__main__":
    logging.basicConfig()

    config = load_config(DEFAULT_CONFIG_LOCATION)
    crawler = WindTurbineCrawler("windmodel", config)
    crawler.crawl_structural(recreate=False)

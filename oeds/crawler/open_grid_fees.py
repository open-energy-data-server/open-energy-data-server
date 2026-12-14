# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Grid fees of German DSOs from the open-grid-fees dataset.

open-grid-fees reads the price sheets the DSOs publish (§ 21 Abs. 4 EnWG), checks
every value and maps the DSOs to postcodes via the MaStR:
https://github.com/open-energy-data-server/open-grid-fees

The crawler loads the data files of the latest release of the dataset on Zenodo into
the schema open_grid_fees, as they are; it replaces the tables on each run, as the files
are small (about 1 MB) and a new release replaces the whole dataset. Views on top give one row
per DSO and year for the dashboards:

- households: base price (EUR/a) and energy price (ct/kWh) of SLP customers
- rlm: power and energy prices below and from 2,500 h per voltage level
- controllable: the § 14a modules 1 to 3 with the SLP energy price
- tariff_profile: the tariff of Modul 3 in each quarter hour of the day
- postcodes: the main DSO of each postcode with the position of its NUTS 3 region
  (needs public.plz of the NUTS crawler)

Set open_grid_fees_data in the config to read the files from elsewhere instead, e.g.
the unreleased state of the repository or a local checkout (a URL or a directory).
"""

import logging
import sys

import pandas as pd
import requests
from sqlalchemy import inspect, text

from oeds.base_crawler import DEFAULT_CONFIG_LOCATION, DownloadOnceCrawler, load_config

log = logging.getLogger(__name__)

REPOSITORY = "https://github.com/open-energy-data-server/open-grid-fees"
# the reviewed state of main, for open_grid_fees_data or without a Zenodo record
DATA_URL = (
    "https://raw.githubusercontent.com/open-energy-data-server/open-grid-fees/main/data"
)
ZENODO_RECORDS = "https://zenodo.org/api/records"
# concept record id of the dataset on Zenodo: resolves to its latest version
ZENODO_CONCEPT_ID = "25200694"
SCHEMA = "open_grid_fees"

metadata_info = {
    "schema_name": SCHEMA,
    "data_source": REPOSITORY,
    "license": "CC-BY-4.0; MaStR-derived tables DL-DE-BY-2.0",
    "description": "Grid fees of German DSOs read from their price sheets, "
    "with the DSOs of each postcode from the MaStR",
    "contact": "",
    "temporal_start": "2009-01-01",
}

# files of the dataset, with the columns read as text
FILES = {
    "grid_fees": {},
    "price_sheets": {},
    "time_windows": {"start": str, "end": str},
    "coverage": {},
    "operators": {"bdew_code": str, "postal_code": str},
    "postcode_operators": {"zip_code": str},
}
# files that older versions of the dataset do not have
OPTIONAL = {"time_windows"}

VIEWS = f"""
CREATE VIEW {SCHEMA}.households AS
SELECT operator_mastr_number, operator_name, year,
    max(value) FILTER (WHERE component = 'base_price') AS base_price,
    max(value) FILTER (WHERE component = 'energy_price') AS energy_price
FROM {SCHEMA}.grid_fees
WHERE customer_group = 'slp'
GROUP BY operator_mastr_number, operator_name, year;

CREATE VIEW {SCHEMA}.rlm AS
SELECT operator_mastr_number, operator_name, year, voltage_level, voltage_level_name,
    max(value) FILTER (WHERE component = 'power_price'
        AND utilisation = 'below_2500h') AS power_price_below,
    max(value) FILTER (WHERE component = 'energy_price'
        AND utilisation = 'below_2500h') AS energy_price_below,
    max(value) FILTER (WHERE component = 'power_price'
        AND utilisation = 'from_2500h') AS power_price_from,
    max(value) FILTER (WHERE component = 'energy_price'
        AND utilisation = 'from_2500h') AS energy_price_from
FROM {SCHEMA}.grid_fees
WHERE customer_group = 'rlm'
GROUP BY operator_mastr_number, operator_name, year, voltage_level, voltage_level_name;

-- the average price in ct/kWh for an annual utilisation time in hours
CREATE FUNCTION {SCHEMA}.rlm_price(r {SCHEMA}.rlm, hours numeric) RETURNS numeric
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN hours < 2500 THEN 100 * r.power_price_below / hours + r.energy_price_below
        ELSE 100 * r.power_price_from / hours + r.energy_price_from
    END
$$;

CREATE VIEW {SCHEMA}.controllable AS
SELECT c.operator_mastr_number, c.operator_name, c.year,
    h.energy_price AS standard_price,
    max(c.value) FILTER (WHERE c.component = 'module_1_discount') AS module_1_discount,
    max(c.value) FILTER (WHERE c.component = 'module_2_energy_price')
        AS module_2_energy_price,
    max(c.value) FILTER (WHERE c.component = 'module_3_energy_price_high')
        AS module_3_high,
    max(c.value) FILTER (WHERE c.component = 'module_3_energy_price_low')
        AS module_3_low
FROM {SCHEMA}.grid_fees c
LEFT JOIN {SCHEMA}.households h
    ON h.operator_mastr_number = c.operator_mastr_number AND h.year = c.year
WHERE c.customer_group = 'controllable'
GROUP BY c.operator_mastr_number, c.operator_name, c.year, h.energy_price;

-- the windows in minutes of the day; an end of 24:00 is 1440
CREATE VIEW {SCHEMA}.windows AS
SELECT *,
    split_part(start, ':', 1)::int * 60 + split_part(start, ':', 2)::int
        AS start_minute,
    split_part("end", ':', 1)::int * 60 + split_part("end", ':', 2)::int
        AS end_minute
FROM {SCHEMA}.time_windows;

-- the tariff of Modul 3 in each quarter hour of the day: 2 high, 1 standard, 0 low
CREATE VIEW {SCHEMA}.tariff_profile AS
SELECT o.operator_mastr_number, o.operator_name, o.year, o.quarter, q.minute,
    coalesce(max(CASE w.tariff WHEN 'high' THEN 2 WHEN 'low' THEN 0 END), 1)
        AS tariff
FROM (SELECT DISTINCT operator_mastr_number, operator_name, year, quarter
      FROM {SCHEMA}.windows) o
CROSS JOIN generate_series(0, 1425, 15) AS q (minute)
LEFT JOIN {SCHEMA}.windows w
    ON w.operator_mastr_number = o.operator_mastr_number
    AND w.year = o.year AND w.quarter = o.quarter
    AND q.minute >= w.start_minute AND q.minute < w.end_minute
GROUP BY o.operator_mastr_number, o.operator_name, o.year, o.quarter, q.minute;
"""

POSTCODES = f"""
CREATE VIEW {SCHEMA}.postcodes AS
SELECT p.zip_code, z.nuts3, z.latitude AS lat, z.longitude AS lon,
    p.operator_mastr_number AS main_operator
FROM {SCHEMA}.postcode_operators p
JOIN public.plz z ON lpad(z.code::text, 5, '0') = p.zip_code
WHERE p.main_operator = 1;
"""


def latest_release(concept_id: str) -> tuple[dict[str, str], str]:
    """The URLs of the files of the latest version of the Zenodo record, by file name,
    and the DOI of that version."""
    response = requests.get(
        f"{ZENODO_RECORDS}/{concept_id}/versions/latest", timeout=120
    )
    response.raise_for_status()
    record = response.json()
    files = {f["key"]: f["links"]["self"] for f in record["files"]}
    log.info("open-grid-fees %s (%s)", record["metadata"].get("version"), record["doi"])
    return files, f"https://doi.org/{record['doi']}"


def locations(config: dict) -> tuple[dict[str, str | None], str]:
    """Where to read each file from, and the source to name in the metadata."""
    base = config.get("open_grid_fees_data")
    concept_id = config.get("open_grid_fees_zenodo") or ZENODO_CONCEPT_ID
    if not base and concept_id:
        files, doi = latest_release(str(concept_id))
        return {name: files.get(f"{name}.csv") for name in FILES}, doi
    if not base:
        log.warning("no release on Zenodo configured, reading main of %s", REPOSITORY)
        base = DATA_URL
    base = base.rstrip("/")
    return {name: f"{base}/{name}.csv" for name in FILES}, base


def read_file(location: str | None, name: str, dtype: dict) -> pd.DataFrame | None:
    """Reads a data file of the dataset; None if an optional file is missing."""
    if location is None:
        if name in OPTIONAL:
            log.warning("%s not in the release, left empty", name)
            return None
        raise FileNotFoundError(f"{name}.csv is not in the release")
    try:
        return pd.read_csv(location, dtype=dtype, keep_default_na=False, na_values=[""])
    except (FileNotFoundError, OSError) as e:
        # pandas raises HTTPError (an OSError) for a missing file on a web server
        if name in OPTIONAL:
            log.warning("%s not found, left empty: %s", location, e)
            return None
        raise


class OpenGridFeesCrawler(DownloadOnceCrawler):
    def structure_exists(self) -> bool:
        # a new release replaces the whole dataset; it is loaded on
        # each run, which takes a few seconds
        return False

    def crawl_structural(self, recreate: bool = False):
        where, source = locations(self.config)
        frames = {
            name: read_file(where[name], name, dtype) for name, dtype in FILES.items()
        }
        if frames["time_windows"] is None:
            frames["time_windows"] = pd.DataFrame(
                columns=[
                    "operator_mastr_number",
                    "operator_name",
                    "year",
                    "carrier",
                    "quarter",
                    "tariff",
                    "start",
                    "end",
                    "source_sha256",
                ]
            ).astype({"year": int, "quarter": int})
        frames["price_sheets"]["fetched_at"] = pd.to_datetime(
            frames["price_sheets"]["fetched_at"], utc=True
        )
        postgres = self.engine.url.drivername.startswith("postgresql")
        with self.engine.begin() as conn:
            if postgres:
                # the views depend on the tables; they are created again below
                conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
                conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
            for name, df in frames.items():
                df.to_sql(name, conn, if_exists="replace", index=False)
            if postgres:
                conn.exec_driver_sql(VIEWS)
                if inspect(conn).has_table("plz", schema="public"):
                    conn.execute(text(POSTCODES))
                else:
                    log.warning("public.plz missing, no view of the postcodes")
        log.info(
            "loaded %s",
            ", ".join(f"{name} ({len(df)})" for name, df in frames.items()),
        )
        if postgres:
            self.set_metadata(dict(metadata_info, data_source=source))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    config = load_config(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_CONFIG_LOCATION)
    crawler = OpenGridFeesCrawler(SCHEMA, config)
    crawler.crawl_structural()

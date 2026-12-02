#!/usr/bin/env python3
# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
This crawler downloads energy datasets from Eurostat (https://ec.europa.eu/eurostat).

It uses the TSV bulk download of the Eurostat SDMX 2.1 dissemination API, which has
no limit on the number of observations (unlike the JSON-stat API).
Every dataset is stored as one long-format table named like the dataset code
(e.g. nrg_bal_c), with its dimensions as columns, and the columns

- time_period: the original period string of Eurostat, e.g. 2023, 2023-S1, 2023-Q2 or 2023-05
- period_start: first day of the period as date (periods are calendar periods, not instants)
- value: the observation as float
- flag: the Eurostat observation flag (e.g. "e" estimated, "p" provisional), empty if there is none

Missing observations (":") are not stored.
The data is a snapshot. A run downloads the datasets that have no crawl_complete row yet,
--recreate downloads all of them again (the monthly oeds-refresh@ unit does that).
A dataset is replaced in one transaction after its download, keeping the table and so the
views on it; a failed download keeps the stored rows.

Optional config keys (or environment variables):
- eurostat_datasets (EUROSTAT_DATASETS): list or comma-separated string of dataset codes (default: DEFAULT_DATASETS)
- eurostat_geo (EUROSTAT_GEO): list or comma-separated string of geo codes (e.g. "DE,EU27_2020") to keep (default: all)
"""

import gzip
import io
import logging
import os
import re
import time

import pandas as pd
import requests
from sqlalchemy import inspect, text

from oeds.base_crawler import (
    DEFAULT_CONFIG_LOCATION,
    DownloadOnceCrawler,
    copy_insert,
    load_config,
)

log = logging.getLogger("eurostat")
log.setLevel(logging.INFO)

metadata_info = {
    "schema_name": "eurostat",
    "data_source": "https://ec.europa.eu/eurostat/web/energy/database",
    "license": "CC-BY-4.0",
    "description": "Energy datasets of Eurostat (balances, capacities, electricity and gas prices, electricity supply)",
    "contact": "",
    "temporal_start": "1985-01-01",
}

EUROSTAT_URL = (
    "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/{code}"
    "?format=TSV&compressed=true"
)

MAX_ATTEMPTS = 3
# small enough that no dataset has to hold its whole melt at once
BLOCK_ROWS = 100_000

DEFAULT_DATASETS = [
    "nrg_bal_c",  # complete energy balances
    "nrg_inf_epcrw",  # electricity production capacities for renewables and wastes
    "nrg_pc_204",  # electricity prices for household consumers (semiannual)
    "nrg_pc_205",  # electricity prices for non-household consumers (semiannual)
    "nrg_pc_202",  # gas prices for household consumers (semiannual)
    "nrg_pc_203",  # gas prices for non-household consumers (semiannual)
    "nrg_cb_e",  # supply, transformation and consumption of electricity
]

_PERIOD = re.compile(r"^(\d{4})(?:-(?:([SQ])(\d)|(\d{2})(?:-(\d{2}))?))?$")


def period_start(period: str) -> pd.Timestamp:
    """First day of an Eurostat period: 2023, 2023-S1, 2023-Q3, 2023-05 or 2023-05-17."""
    m = _PERIOD.match(period.strip())
    if not m:
        raise ValueError(f"unknown Eurostat period: {period!r}")
    year, kind, num, month, day = m.groups()
    if kind == "S":
        month = 1 + 6 * (int(num) - 1)
    elif kind == "Q":
        month = 1 + 3 * (int(num) - 1)
    return pd.Timestamp(int(year), int(month or 1), int(day or 1))


def parse_block(wide: pd.DataFrame, geo: set[str] | None = None) -> pd.DataFrame:
    """Converts one block of the wide Eurostat table (dimensions in the first column,
    one column per period) to the long format described in parse_tsv."""
    # header of first column: "freq,nrg_bal,siec,unit,geo\TIME_PERIOD"
    dims = wide.columns[0].split("\\")[0].split(",")
    dims = [d.strip() for d in dims]
    wide.columns = ["dims"] + [c.strip() for c in wide.columns[1:]]
    keys = wide.pop("dims").str.split(",", expand=True)
    if keys.shape[1] != len(dims):
        raise ValueError(
            f"expected {len(dims)} dimensions per row, found {keys.shape[1]}"
        )
    keys.columns = dims
    if geo is not None and "geo" in keys.columns:
        mask = keys["geo"].isin(geo)
        keys, wide = keys[mask], wide[mask]
    df = pd.concat([keys, wide], axis=1).melt(
        id_vars=dims, var_name="time_period", value_name="raw"
    )
    df["raw"] = df["raw"].str.strip()
    df = df[df["raw"].notna() & (df["raw"] != ":") & (df["raw"] != "")]
    parts = df["raw"].str.extract(r"^(-?[\d.]+(?:[eE][-+]?\d+)?)\s*([a-zA-Z]*)$")
    df["value"] = pd.to_numeric(parts[0], errors="coerce")
    df["flag"] = parts[1].fillna("")
    df = df[df["value"].notna()]
    starts = {p: period_start(p).date() for p in df["time_period"].unique()}
    df["period_start"] = df["time_period"].map(starts)
    columns = dims + ["time_period", "period_start", "value", "flag"]
    return df[columns].reset_index(drop=True)


def parse_tsv(content: str, geo: set[str] | None = None) -> pd.DataFrame:
    """Converts the Eurostat TSV (dimensions in the first column, one column per period)
    to a long table with the dimensions, time_period, period_start, value and flag."""
    return parse_block(pd.read_csv(io.StringIO(content), sep="\t", dtype=str), geo)


def iter_tsv(
    content: str, geo: set[str] | None = None, block_rows: int = BLOCK_ROWS
) -> pd.DataFrame:
    """Same as parse_tsv, but one long table per block of block_rows source rows.

    The tables are written block by block, which keeps the largest dataset from
    doubling its melt into memory.
    """
    blocks = pd.read_csv(
        io.StringIO(content), sep="\t", dtype=str, chunksize=block_rows
    )
    for wide in blocks:
        yield parse_block(wide, geo)


def _as_list(value) -> list[str] | None:
    if isinstance(value, str):
        value = [v.strip() for v in value.split(",") if v.strip()]
    return list(value) if value else None


class EurostatCrawler(DownloadOnceCrawler):
    def __init__(self, schema_name, config):
        super().__init__(schema_name, config)
        self.datasets = (
            _as_list(
                self.config.get("eurostat_datasets") or os.getenv("EUROSTAT_DATASETS")
            )
            or DEFAULT_DATASETS
        )
        geo = _as_list(self.config.get("eurostat_geo") or os.getenv("EUROSTAT_GEO"))
        self.geo = set(geo) if geo else None

    def crawled_datasets(self) -> set[str]:
        """The datasets with a crawl_complete row, i.e. written completely."""
        if not inspect(self.engine).has_table("crawl_complete"):
            return set()
        return set(
            pd.read_sql("select dataset from crawl_complete", self.engine).dataset
        )

    def structure_exists(self) -> bool:
        return set(self.datasets) <= self.crawled_datasets()

    def mark_crawled(self, conn, code: str) -> None:
        """Records code in crawl_complete, inside the transaction that wrote it."""
        if not inspect(conn).has_table("crawl_complete"):
            conn.execute(
                text(
                    "CREATE TABLE crawl_complete (dataset TEXT PRIMARY KEY, refreshed_at TEXT)"
                )
            )
        conn.execute(text("DELETE FROM crawl_complete WHERE dataset = :d"), {"d": code})
        conn.execute(
            text("INSERT INTO crawl_complete (dataset, refreshed_at) VALUES (:d, :t)"),
            # text, not a timestamp, so sqlite and postgresql store the same value
            {"d": code, "t": pd.Timestamp.now(tz="UTC").isoformat()},
        )

    def unmark(self, code: str) -> None:
        """Removes the marker of code, so the next run without --recreate retries it."""
        if inspect(self.engine).has_table("crawl_complete"):
            with self.engine.begin() as conn:
                conn.execute(
                    text("DELETE FROM crawl_complete WHERE dataset = :d"), {"d": code}
                )

    def download_dataset(self, code: str) -> bytes:
        """Fetches the compressed TSV of one dataset, giving up on 4xx where no retry helps."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = requests.get(EUROSTAT_URL.format(code=code), timeout=600)
                response.raise_for_status()
                return gzip.decompress(response.content)
            except requests.RequestException as e:
                if attempt == MAX_ATTEMPTS or (
                    e.response is not None and e.response.status_code < 500
                ):
                    raise
                log.warning(f"Eurostat {code}: attempt {attempt} failed: {e}")
                time.sleep(30 * attempt)

    def write_dataset(self, code: str) -> int:
        """Replaces the rows of one dataset with the current source and returns their count.

        An existing table is emptied and filled in one transaction, not dropped, so views on
        it keep working. If the source has other dimensions than the table, the insert fails
        and the stored rows stay; --recreate does not change that, drop the table by hand.
        """
        if not re.fullmatch(r"\w+", code):
            raise ValueError(f"unexpected dataset code: {code!r}")
        tsv = self.download_dataset(code).decode("utf-8")
        postgres = self.engine.url.drivername.startswith("postgresql")
        written = 0
        dims = []
        with self.engine.begin() as conn:
            existed = inspect(conn).has_table(code)
            if existed:
                conn.execute(text(f'DELETE FROM "{code}"'))
            for block in iter_tsv(tsv, self.geo):
                if not written:
                    dims = [
                        c
                        for c in block.columns
                        if c not in ("time_period", "period_start", "value", "flag")
                    ]
                block.to_sql(
                    code,
                    conn,
                    if_exists="append",
                    index=False,
                    method=copy_insert if postgres else None,
                    chunksize=50000,
                )
                written += len(block)
            if not written and existed:
                # rolls the DELETE back: an empty source must not wipe stored rows
                raise ValueError(f"Eurostat {code}: no rows, the stored rows are kept")
            if not written:
                log.warning(f"Eurostat {code}: no rows left after the geo filter")
            elif postgres and not existed:
                self.add_series_key(conn, code, dims)
            self.mark_crawled(conn, code)
        return written

    def add_series_key(self, conn, code: str, dims: list[str]) -> None:
        """The source has one row per series and period, so that pair is the primary key.
        Geo and period are indexed apart from it, as queries start there and the key leads
        with the other dimensions."""
        key = ", ".join(f'"{c}"' for c in dims + ["time_period"])
        conn.execute(text(f'ALTER TABLE "{code}" ADD PRIMARY KEY ({key})'))
        if "geo" in dims:
            conn.execute(
                text(
                    f'CREATE INDEX "{code}_geo_period" ON "{code}" ("geo", "time_period")'
                )
            )

    def crawl_structural(self, recreate: bool = False):
        crawled = set() if recreate else self.crawled_datasets()
        todo = [code for code in self.datasets if code not in crawled]
        if not todo:
            return
        failed = []
        for code in todo:
            log.info(f"Download Eurostat dataset {code}")
            try:
                rows = self.write_dataset(code)
            except Exception as e:
                log.error(f"Eurostat dataset {code} failed: {e}")
                failed.append(code)
                self.unmark(code)
                continue
            log.info(f"Wrote {rows} rows to {code}")
        if self.engine.url.drivername.startswith("postgresql"):
            self.set_metadata(metadata_info)
        if failed:
            # the failed datasets keep their stored rows but lose their marker, so a run
            # without --recreate downloads only them again
            raise RuntimeError(f"Eurostat: {len(failed)} datasets failed: {failed}")


if __name__ == "__main__":
    logging.basicConfig()

    config = load_config(DEFAULT_CONFIG_LOCATION)
    crawler = EurostatCrawler("eurostat", config)
    crawler.crawl_structural()

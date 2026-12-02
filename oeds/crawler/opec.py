# SPDX-FileCopyrightText: Florian Maurer, Christian Rieke
#
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
This retrieves OPEC raw oil prices since 2003 from OPEC.
The request url can not be accessed from requests, we therefore need to use cloudscraper.
As it is "protected" by cloudflare.

However, the following works:
    curl 'https://www.opec.org/basket/basketDayArchives.xml' --compressed -H 'User-Agent: Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/2'

while wget does not work:
    wget --header='User-Agent: Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/2' --compression=auto 'https://www.opec.org/basket/basketDayArchives.xml'

The resulting dataframe is in USD/Barrel, so we convert it to €/kWh (thermal).

required imports
!pip install cloudscraper lxml yfinance
"""

import logging
from io import StringIO

import cloudscraper
import pandas as pd
import yfinance as yf
from sqlalchemy import text

from oeds.base_crawler import DEFAULT_CONFIG_LOCATION, DownloadOnceCrawler, load_config

log = logging.getLogger("opec")
log.setLevel(logging.INFO)

metadata_info = {
    "schema_name": "opec",
    "data_source": "https://www.opec.org/opec_web/en/data_graphs/40.htm",
    "license": "https://www.opec.org/opec_web/en/35.htm",
    "description": "OPEC crude oil price data in USD/barrel, calculated €/kWh prices from Yahoo",
    "contact": "",
    "temporal_start": "2003-01-02",
}

headers = {
    "Host": "www.opec.org",
    # "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:129.0) Gecko/20100101 Firefox/128.0",
}

DOWNLOAD_URL = "https://www.opec.org/basket/basketDayArchives.xml"
# without a timeout a stalled server holds the crawl lock of the scheduled runs
REQUEST_TIMEOUT = 60


def crawl_opec_data():
    retries = 0
    max_retries = 5
    resp = None
    while retries < max_retries:
        scraper = cloudscraper.create_scraper()
        resp = scraper.get(DOWNLOAD_URL, headers=headers, timeout=REQUEST_TIMEOUT)

        if resp.status_code == 403:
            # cloudflare blocks the address, waiting does not lift the block
            break
        if resp.status_code > 200:
            retries += 1
            log.info("Error downloading data, retrying (%i/%i)", retries, max_retries)
            import time

            time.sleep(2**retries)
        else:
            break

    if not resp or resp.status_code > 200:
        status = resp.status_code if resp is not None else "no response"
        raise RuntimeError(
            f"Could not download OPEC data (HTTP {status}), the stored table is kept"
        )
    df = pd.read_xml(StringIO(resp.text), parse_dates=["data"]).set_index("data")

    start = df.index[0].strftime("%Y-%m-%d")
    end = df.index[-1].strftime("%Y-%m-%d")
    # Download USD/EUR exchange rate data

    yahoo_crude_oil = yf.download("CL=F", start=start, end=end)
    usdeur = yf.download("USDEUR=X", start=start, end=end)
    df.index.rename("date", inplace=True)
    df.rename(columns={"val": "usd_per_barrel"}, inplace=True)
    # fill missing index values in opec_price which are missing in yahoo finance data
    df["usd_eur"] = usdeur["Close"]["USDEUR=X"].reindex(df.index).bfill().ffill()
    # CL=F is the WTI front month, not the Brent or the OPEC basket price
    df["yahoo_usd_per_barrel"] = (
        yahoo_crude_oil["Close"]["CL=F"].reindex(df.index).bfill().ffill()
    )
    # yfinance returns empty frames instead of raising, which would replace
    # the stored prices with empty euro columns
    if df["usd_eur"].isna().all() or df["yahoo_usd_per_barrel"].isna().all():
        raise RuntimeError("no exchange rate or crude oil price from yahoo finance")
    df["euro_per_barrel"] = df["usd_eur"] * df["usd_per_barrel"]
    # convert euro/barrel to euro/kWh (thermal)
    # 159L, 10kWh/L
    df["euro_per_kwh"] = df["euro_per_barrel"] / 159 / 10
    return df


class OpecDownloader(DownloadOnceCrawler):
    def structure_exists(self) -> bool:
        try:
            with self.engine.connect() as conn:
                return conn.execute(text("SELECT 1 from opec limit 1")).scalar() == 1
        except Exception:
            return False

    def crawl_structural(self, recreate: bool = False):
        if not self.structure_exists() or recreate:
            log.info("Downloading OPEC data")
            df = crawl_opec_data()
            with self.engine.begin() as conn:
                df.to_sql("opec", conn, if_exists="replace", index=True)
            log.info("Finished writing OPEC data")

        self.create_hypertable_if_not_exists()

    def create_hypertable_if_not_exists(self) -> None:
        self.create_single_hypertable_if_not_exists("opec", "date")


if __name__ == "__main__":
    logging.basicConfig()

    config = load_config(DEFAULT_CONFIG_LOCATION)
    opec = OpecDownloader("opec", config=config)
    opec.crawl_structural(recreate=False)

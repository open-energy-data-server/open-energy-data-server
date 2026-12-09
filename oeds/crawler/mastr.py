# SPDX-FileCopyrightText: Florian Maurer, Christian Rieke
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import logging

from sqlalchemy import inspect, text

from oeds.base_crawler import (
    DEFAULT_CONFIG_LOCATION,
    DownloadOnceCrawler,
    load_config,
)

logging.getLogger("open_mastr.utils.config").setLevel(logging.WARNING)

from open_mastr import Mastr  # noqa
from open_mastr.utils.sqlalchemy_views import (  # noqa
    OLD_MASTR_TABLE_TO_OLD_DB_TABLE_NAME,
)

metadata_info = {
    "schema_name": "mastr",
    "data_source": "https://download.marktstammdatenregister.de/Gesamtdatenexport",
    "license": "DL-DE/BY-2-0",
    "description": "Marktstammdatenregistrer. Registration data for energy users in germany by energy type and usage.",
    "contact": "",
    "temporal_start": "2019-01-31",
}


class MastrDownloader(DownloadOnceCrawler):
    def structure_exists(self) -> bool:
        query = text("SELECT 1 from balancing_area limit 1")
        try:
            with self.engine.connect() as conn:
                return conn.execute(query).scalar() == 1
        except Exception:
            return False

    def drop_compatibility_views(self) -> None:
        """open-MaStR drops its tables before a download, but not the views with the
        old table names it created on them, so the drop fails; it creates them again."""
        views = set(inspect(self.engine).get_view_names())
        quote = self.engine.dialect.identifier_preparer.quote
        with self.engine.begin() as conn:
            for view in sorted(
                views & set(OLD_MASTR_TABLE_TO_OLD_DB_TABLE_NAME.values())
            ):
                conn.execute(text(f"DROP VIEW {quote(view)}"))

    def crawl_structural(self, recreate: bool = False):
        if not self.structure_exists() or recreate:
            self.drop_compatibility_views()
            mastr_downloader = Mastr(engine=self.engine)
            mastr_downloader.download()


if __name__ == "__main__":
    logging.basicConfig()

    config = load_config(DEFAULT_CONFIG_LOCATION)
    mastr = MastrDownloader("mastr", config=config)
    mastr.crawl_structural(recreate=False)

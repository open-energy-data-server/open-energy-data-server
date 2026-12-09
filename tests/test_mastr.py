# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import pytest
from sqlalchemy import inspect, text

mastr = pytest.importorskip("oeds.crawler.mastr")


def test_views_of_open_mastr_are_dropped_before_the_download():
    from oeds.base_crawler import empty_config

    config = empty_config()
    config["db_uri"] = "sqlite://"
    crawler = mastr.MastrDownloader("test", config)
    with crawler.engine.begin() as conn:
        conn.execute(text('CREATE TABLE "Netze" (id INTEGER)'))
        conn.execute(text('CREATE VIEW grids AS SELECT * FROM "Netze"'))
        conn.execute(text('CREATE VIEW my_view AS SELECT * FROM "Netze"'))

    crawler.drop_compatibility_views()

    inspector = inspect(crawler.engine)
    assert inspector.get_view_names() == ["my_view"]
    assert inspector.get_table_names() == ["Netze"]

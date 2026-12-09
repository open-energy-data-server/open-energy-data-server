# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import pytest
from oeds.crawler.ladesaeulenregister import decode_csv

TEXT = "Ladeeinrichtungs-ID;Längengrad;Straße\n1;6,08;Hauptstraße\n"


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-8", "cp1252"])
def test_register_is_decoded_in_either_published_encoding(encoding):
    assert decode_csv(TEXT.encode(encoding)) == TEXT

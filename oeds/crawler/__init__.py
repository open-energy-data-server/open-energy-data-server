# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

from oeds.base_crawler import BaseCrawler
from oeds.crawler.chargepoint import ChargepointDownloader
from oeds.crawler.dwd import DWDCrawler
from oeds.crawler.e2watch import E2WatchCrawler
from oeds.crawler.ecmwf_crawler import EcmwfCrawler, EcmwfLandCrawler
from oeds.crawler.eic_mapping import EicMappingCrawler
from oeds.crawler.entsoe_crawler import EntsoeCrawler
from oeds.crawler.entsog import EntsogCrawler
from oeds.crawler.eurostat_crawler import EurostatCrawler
from oeds.crawler.eview import EViewCrawler
from oeds.crawler.fernwaerme_preisuebersicht import FWCrawler
from oeds.crawler.frequency import FrequencyCrawler
from oeds.crawler.gie_crawler import GieCrawler
from oeds.crawler.instrat_pl import InstratPlCrawler
from oeds.crawler.iwugebaeudetypen import IwuCrawler
from oeds.crawler.jao_crawler import JaoCrawler
from oeds.crawler.jrc_idees import JrcIdeesCrawler
from oeds.crawler.kelmarsh import KelmarshCrawler
from oeds.crawler.ladesaeulenregister import LadesaeulenregisterCrawler
from oeds.crawler.londondatastore import LondonLoadData
from oeds.crawler.mastr import MastrDownloader
from oeds.crawler.netztransparenz import NetztransparenzCrawler
from oeds.crawler.ninja import NinjaCrawler
from oeds.crawler.nrw_kwp_waermedichte import KwpCrawler
from oeds.crawler.nuts_mapper import NutsCrawler
from oeds.crawler.oep import OepCrawler
from oeds.crawler.opec import OpecDownloader
from oeds.crawler.open_grid_fees import OpenGridFeesCrawler
from oeds.crawler.opsd import OpsdCrawler
from oeds.crawler.powerplantmatching import PowerplantmatchingCrawler
from oeds.crawler.refit import RefitCrawler
from oeds.crawler.regelleistung import RegelleistungCrawler
from oeds.crawler.smard import SmardCrawler
from oeds.crawler.synpro import SynproLoadProfileCrawler
from oeds.crawler.vea_industrial_load_profiles import IndustrialLoadProfileCrawler
from oeds.crawler.windmodel import WindTurbineCrawler

crawlers: dict[str, type[BaseCrawler]] = {
    "public": NutsCrawler,
    "chargepoint": ChargepointDownloader,
    "e2watch": E2WatchCrawler,
    "dwd": DWDCrawler,
    "ecmwf": EcmwfCrawler,
    "ecmwf_land": EcmwfLandCrawler,
    "eic_mapping": EicMappingCrawler,
    "entsoe": EntsoeCrawler,
    "entsog": EntsogCrawler,
    "eurostat": EurostatCrawler,
    "eview": EViewCrawler,
    "fernwaerme_preisuebersicht": FWCrawler,
    "frequency": FrequencyCrawler,
    "gie": GieCrawler,
    "instrat_pl": InstratPlCrawler,
    "iwugebaeudetypen": IwuCrawler,
    "jao": JaoCrawler,
    "kelmarsh": KelmarshCrawler,
    "jrc_idees": JrcIdeesCrawler,
    "ladesaeulenregister": LadesaeulenregisterCrawler,
    "londondatastore": LondonLoadData,
    "mastr": MastrDownloader,
    "netztransparenz": NetztransparenzCrawler,
    "ninja": NinjaCrawler,
    "nrw_kwp_waermedichte": KwpCrawler,
    "oep": OepCrawler,
    "opec": OpecDownloader,
    "open_grid_fees": OpenGridFeesCrawler,
    "opsd": OpsdCrawler,
    "powerplantmatching": PowerplantmatchingCrawler,
    "refit": RefitCrawler,
    "regelleistung": RegelleistungCrawler,
    "smard": SmardCrawler,
    "synpro": SynproLoadProfileCrawler,
    "vea_industrial_load_profiles": IndustrialLoadProfileCrawler,
    "windmodel": WindTurbineCrawler,
}

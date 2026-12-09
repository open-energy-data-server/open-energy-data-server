#!/usr/bin/env python3
# SPDX-FileCopyrightText: Florian Maurer
#
# SPDX-License-Identifier: AGPL-3.0-or-later
import argparse
import logging
import os
from pathlib import Path

from oeds.base_crawler import (
    BaseCrawler,
    ContinuousCrawler,
    DownloadOnceCrawler,
    empty_config,
    is_missing_credential,
    load_config,
    missing_config,
)

log = logging.getLogger("OEDS")
log.setLevel(logging.INFO)


def start_crawler(crawler: BaseCrawler, recreate: bool = False):
    if isinstance(crawler, DownloadOnceCrawler):
        crawler.crawl_structural(recreate=recreate)
    if isinstance(crawler, ContinuousCrawler):
        crawler.crawl_temporal()


def cli(args=None):
    parser = argparse.ArgumentParser(description="Open-Energy-Data-Server CLI")
    parser.add_argument(
        "--db",
        type=str,
        help="set the DB URI",
    )
    parser.add_argument(
        "--crawler-list", nargs="*", help="List of crawlers to run (default: all)"
    )
    parser.add_argument(
        "-l",
        "--loglevel",
        help="logging level used for file log",
        default="INFO",
        type=str,
        metavar="LOGLEVEL",
        choices=set(logging._nameToLevel.keys()),
    )
    parser.add_argument("--config", type=str, help="Path to config.yaml")
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="download snapshot data (e.g. mastr) again, even if it exists",
    )
    parsed_args = parser.parse_args(args)

    # the logger name shows which crawler (or library) a line comes from;
    # under systemd (JOURNAL_STREAM is set) journald adds the timestamp itself
    log_format = "%(levelname)s [%(name)s] %(message)s"
    if not os.getenv("JOURNAL_STREAM"):
        log_format = "%(asctime)s " + log_format
    root = logging.getLogger()
    handlers = root.handlers[:]
    from oeds.crawler import crawlers

    # open_mastr replaces the logging config on import (its own format and a debug
    # log file in ~/.open-MaStR/logs): restore the handlers from before the import
    for handler in root.handlers[:]:
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    for handler in handlers:
        if handler not in root.handlers:
            root.addHandler(handler)
    logging.basicConfig(level=parsed_args.loglevel, format=log_format)

    if parsed_args.crawler_list:
        selected_crawlers = []
        for item in parsed_args.crawler_list:
            selected_crawlers.extend([c.strip() for c in item.split(",") if c.strip()])
    else:
        selected_crawlers = list(crawlers.keys())

    if parsed_args.config:
        config = load_config(parsed_args.config)
    elif os.getenv("OEDS_CONFIG") and Path(os.getenv("OEDS_CONFIG")).exists():
        config = load_config(os.getenv("OEDS_CONFIG"))
    elif Path("config.yml").exists():
        config = load_config("config.yml")
    elif (Path(__file__).parent.parent / "config.yml").exists():
        config = load_config(Path(__file__).parent.parent / "config.yml")
    else:
        config = empty_config()

    if parsed_args.db:
        config["db_uri"] = parsed_args.db
    elif ("db_uri" not in config or not config["db_uri"]) and os.getenv("OEDS_DB_URI"):
        config["db_uri"] = os.getenv("OEDS_DB_URI")

    failed = []
    skipped = []
    for crawler_name in selected_crawlers:
        log.info("Starting crawler: %s", crawler_name)
        try:
            crawler_class = crawlers[crawler_name]
        except KeyError:
            raise ValueError(f"crawler {crawler_name} does not exist")

        for key in crawler_class.REQUIRED_CONFIG:
            if is_missing_credential(config.get(key)) and os.getenv(key.upper()):
                config[key] = os.getenv(key.upper())
        # checked before any request is sent; an unconfigured source is only an
        # error if the crawler was selected explicitly
        missing = [
            f"config key {k} (or env {k.upper()})"
            for k in missing_config(crawler_class, config)
        ] + crawler_class.missing_setup()
        if missing:
            log.warning(
                "skipping crawler %s: missing %s", crawler_name, ", ".join(missing)
            )
            (failed if parsed_args.crawler_list else skipped).append(crawler_name)
            continue

        # one failing crawler must not abort the others
        try:
            crawler = crawler_class(crawler_name, config)
            start_crawler(crawler, recreate=parsed_args.recreate)
        except Exception:
            log.exception("crawler %s failed", crawler_name)
            failed.append(crawler_name)

    if skipped:
        log.warning(
            "%d crawler(s) skipped for missing credentials: %s",
            len(skipped),
            ", ".join(skipped),
        )
    if failed:
        log.error("%d crawler(s) failed: %s", len(failed), ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())

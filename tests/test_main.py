# SPDX-FileCopyrightText: OEDS Contributors
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import socket

import oeds.crawler
import pytest
import requests
from oeds import main
from oeds.base_crawler import ContinuousCrawler


def test_failing_crawler_does_not_abort_run(monkeypatch):
    started = []

    class Broken(ContinuousCrawler):
        def __init__(self, schema_name, config):
            raise ValueError("no credentials")

    class Failing(ContinuousCrawler):
        def __init__(self, schema_name, config):
            pass

    class Good(Failing):
        pass

    monkeypatch.setattr(
        oeds.crawler, "crawlers", {"broken": Broken, "failing": Failing, "good": Good}
    )
    monkeypatch.setattr(
        main,
        "start_crawler",
        lambda crawler, recreate=False: (
            (_ for _ in ()).throw(RuntimeError("boom"))
            if type(crawler) is Failing
            else started.append(type(crawler))
        ),
    )
    args = ["--db", "sqlite://", "--config", "/nonexistent.yml"]
    monkeypatch.setattr(main, "load_config", lambda path: {})
    result = main.cli(args + ["--crawler-list", "broken", "failing", "good"])
    assert started == [Good]
    assert result == 1


def test_all_crawlers_succeed_returns_zero(monkeypatch):
    class Good(ContinuousCrawler):
        def __init__(self, schema_name, config):
            pass

    monkeypatch.setattr(oeds.crawler, "crawlers", {"good": Good})
    monkeypatch.setattr(main, "start_crawler", lambda crawler, recreate=False: None)
    assert main.cli(["--db", "sqlite://", "--crawler-list", "good"]) == 0


def test_unknown_crawler_raises(monkeypatch):
    monkeypatch.setattr(oeds.crawler, "crawlers", {})
    with pytest.raises(ValueError):
        main.cli(["--db", "sqlite://", "--crawler-list", "nope"])


def test_recreate_is_passed_to_snapshot_crawlers(monkeypatch):
    from oeds.base_crawler import DownloadOnceCrawler

    calls = []

    class Snapshot(DownloadOnceCrawler):
        def __init__(self, schema_name, config):
            pass

        def crawl_structural(self, recreate=False):
            calls.append(recreate)

    monkeypatch.setattr(oeds.crawler, "crawlers", {"snap": Snapshot})
    main.cli(["--db", "sqlite://", "--crawler-list", "snap"])
    main.cli(["--db", "sqlite://", "--crawler-list", "snap", "--recreate"])
    assert calls == [False, True]


def test_all_snapshot_crawlers_accept_recreate():
    from inspect import signature

    from oeds.base_crawler import DownloadOnceCrawler

    for name, crawler_class in oeds.crawler.crawlers.items():
        if issubclass(crawler_class, DownloadOnceCrawler):
            params = signature(crawler_class.crawl_structural).parameters
            assert "recreate" in params, name


@pytest.mark.parametrize("explicit", [True, False])
@pytest.mark.parametrize(
    "name", [n for n, c in oeds.crawler.crawlers.items() if c.REQUIRED_CONFIG]
)
def test_crawler_without_credentials_sends_no_request(
    name, explicit, monkeypatch, caplog
):
    def fail(*args, **kwargs):
        raise AssertionError("crawler started without credentials")

    monkeypatch.setattr(socket.socket, "connect", fail)
    monkeypatch.setattr(requests.Session, "send", fail)
    monkeypatch.setattr(main, "start_crawler", fail)
    required = oeds.crawler.crawlers[name].REQUIRED_CONFIG
    for key in required:
        monkeypatch.delenv(key.upper(), raising=False)
    # the first key is a placeholder from config.example.yml, the others are absent
    config = {required[0]: f"YOUR_{required[0].upper()}"}
    monkeypatch.setattr(main, "load_config", lambda path: config)
    if not explicit:
        # a run of all crawlers, reduced to this one
        monkeypatch.setattr(
            oeds.crawler, "crawlers", {name: oeds.crawler.crawlers[name]}
        )

    args = ["--db", "sqlite://", "--config", "x.yml"]
    if explicit:
        args += ["--crawler-list", name]
    # explicitly selected: failed, part of a run of all crawlers: skipped
    assert main.cli(args) == (1 if explicit else 0)
    for key in required:
        assert f"{key} (or env {key.upper()})" in caplog.text


@pytest.mark.parametrize(
    ("configured", "used"),
    [
        ("", "s3cret"),
        ("   ", "s3cret"),
        ("YOUR_DEMO_KEY", "s3cret"),
        ("from-config", "from-config"),
    ],
)
def test_credentials_are_read_from_environment(monkeypatch, caplog, configured, used):
    seen = []

    class NeedsKey(ContinuousCrawler):
        REQUIRED_CONFIG = ("demo_api_key",)

        def __init__(self, schema_name, config):
            seen.append(config["demo_api_key"])

    monkeypatch.setattr(oeds.crawler, "crawlers", {"demo": NeedsKey})
    monkeypatch.setattr(main, "start_crawler", lambda crawler, recreate=False: None)
    monkeypatch.setattr(main, "load_config", lambda path: {"demo_api_key": configured})
    monkeypatch.setenv("DEMO_API_KEY", "s3cret")

    args = ["--db", "sqlite://", "--config", "x.yml", "--crawler-list", "demo"]
    assert main.cli(args) == 0
    assert seen == [used]
    assert used not in caplog.text


@pytest.mark.parametrize("explicit", [True, False])
def test_crawler_with_missing_setup_is_skipped(explicit, monkeypatch, caplog):
    class NeedsFile(ContinuousCrawler):
        @classmethod
        def missing_setup(cls):
            return ["~/.demorc"]

        def __init__(self, schema_name, config):
            raise AssertionError("crawler started without credentials")

    monkeypatch.setattr(oeds.crawler, "crawlers", {"demo": NeedsFile})
    monkeypatch.setattr(main, "load_config", lambda path: {})

    args = ["--db", "sqlite://", "--config", "x.yml"]
    if explicit:
        args += ["--crawler-list", "demo"]
    # explicitly selected: failed, part of a run of all crawlers: skipped
    assert main.cli(args) == (1 if explicit else 0)
    assert "skipping crawler demo: missing ~/.demorc" in caplog.text

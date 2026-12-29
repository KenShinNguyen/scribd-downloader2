"""Command-line compatibility, precedence and browser settings."""

import json
import os
import subprocess
import sys
from unittest.mock import Mock, call

import pytest

from conftest import ROOT, SCRIPT
from scribd_downloader import __version__, cli, pdf
from scribd_downloader.browser import build_chrome_options
from scribd_downloader.config import Settings


def test_entry_points_match_and_never_echo_links():
    env = dict(os.environ, SCRIBD_EXPORT_BATCH_SIZE="5", SCRIBD_HEADLESS="yes")
    outputs = []
    for entry in ([str(SCRIPT)], ["-m", "scribd_downloader"]):
        result = subprocess.run(
            [sys.executable, *entry, "--show-config", "--no-headless",
             "scribd.com/document/123?secret_password=hidden"],
            cwd=ROOT, env=env, check=True, capture_output=True, text=True, timeout=15,
        )
        assert "hidden" not in result.stdout + result.stderr
        outputs.append(json.loads(result.stdout))
    assert outputs[0] == outputs[1]
    assert outputs[0]["export_batch_size"] == 5
    assert outputs[0]["headless"] is False


def test_options_override_env_for_each_run(monkeypatch, tmp_path):
    monkeypatch.setenv("SCRIBD_HEADLESS", "0")
    monkeypatch.setenv("SCRIBD_EXPORT_BATCH_SIZE", "bad")
    download = Mock()
    monkeypatch.setattr(cli, "download_document", download)
    args = ["scribd.com/document/123", "-o", str(tmp_path)]
    cli.main([*args, "--batch-size", "4", "--headless", "--page-timeout", "33",
              "--ready-timeout", "44", "--cdp-timeout", "555", "--print-retries", "0"])
    assert download.call_args.kwargs["settings"] == Settings(
        export_batch_size=4, headless=True, page_load_timeout=33,
        document_ready_timeout=44, cdp_timeout=555, print_retries=0,
    )
    monkeypatch.setenv("SCRIBD_EXPORT_BATCH_SIZE", "6")
    cli.main(args)
    assert download.call_args.kwargs["settings"].export_batch_size == 6
    assert download.call_args.kwargs["settings"].headless is False


@pytest.mark.parametrize("key,value", [
    ("HEADLESS", "maybe"), ("CDP_TIMEOUT", "0"), ("PAGE_LOAD_TIMEOUT", "9"),
    ("EXPORT_BATCH_SIZE", "invalid"), ("DOCUMENT_READY_TIMEOUT", "-1"),
    ("PRINT_RETRIES", "-1"),
])
def test_invalid_settings_stop_before_prompt(key, value, monkeypatch, capsys):
    key = "SCRIBD_" + key
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert key in error
    assert "Traceback" not in error


def test_version_available_even_with_bad_environment(monkeypatch, capsys):
    monkeypatch.setenv("SCRIBD_CDP_TIMEOUT", "bad")
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_chrome_visibility(tmp_path):
    assert "--headless=new" in build_chrome_options(tmp_path, settings=Settings()).arguments
    options = build_chrome_options(tmp_path, settings=Settings(headless=False))
    assert "--headless=new" not in options.arguments


def test_page_batches_restore_transport_timeout():
    driver = Mock()
    driver.execute_script.return_value = 5
    driver.execute_async_script.return_value = {"supported": True, "failed": []}
    settings = Settings(export_batch_size=2, page_load_timeout=40, cdp_timeout=910)
    seen = []

    def collect(numbers):
        assert driver.command_executor.client_config.timeout == 910
        seen.append(numbers)

    pdf.save_pdf_pages_individually(
        driver, "", settings=settings, write_pdf=False, on_batch_loaded=collect,
    )
    assert seen == [[1, 2], [3, 4], [5]]
    assert driver.set_script_timeout.call_args_list == [call(50)] * 3
    assert all(c.args[-1] == 40000 for c in driver.execute_async_script.call_args_list)


def test_disable_retries(monkeypatch, tmp_path):
    driver = Mock()
    driver.execute_script.return_value = 1
    driver.execute_async_script.return_value = {"supported": True, "failed": []}
    render = Mock(return_value=None)
    monkeypatch.setattr(pdf, "export_single_page", render)
    with pytest.raises(RuntimeError, match="Page 1 of 1"):
        pdf.save_pdf_pages_individually(driver, tmp_path / "sample.pdf", settings=Settings(print_retries=0))
    render.assert_called_once()
    assert not list(tmp_path.iterdir())

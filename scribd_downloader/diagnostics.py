"""Wait for the viewer and explain load failures."""

import os
import time

from selenium.common.exceptions import WebDriverException

from .config import Settings
from .urls import redact_url


def count_document_pages(driver):
    """Return how many Scribd pages the viewer currently knows about."""
    return driver.execute_script(
        """
        const outer = document.querySelectorAll('.outer_page').length;
        const manager = window.docManager;
        const managed = manager && manager.pages
            ? Object.values(manager.pages).filter(Boolean).length
            : 0;
        return Math.max(outer, managed);
        """
    ) or 0


def wait_for_document_ready(
    driver,
    timeout_seconds=None,
    poll_seconds=0.25,
):
    """
    Wait until the Scribd viewer has created its page list.

    The old code slept for a fixed second, which is too short on slow servers
    and VPS machines (issue #7). This polls until the page count is non-zero
    and unchanged across two checks, or until the timeout.

    Returns:
        The page count, or 0 if no pages appeared in time.
    """
    if timeout_seconds is None:
        timeout_seconds = Settings.from_env().document_ready_timeout
    deadline = time.monotonic() + timeout_seconds
    last_count = -1
    stable_checks = 0

    while True:
        try:
            count = count_document_pages(driver)
        except WebDriverException:
            count = 0

        if count > 0 and count == last_count:
            stable_checks += 1
            if stable_checks >= 2:
                return count
        else:
            stable_checks = 0

        last_count = count

        if time.monotonic() >= deadline:
            return count

        time.sleep(poll_seconds)


def classify_load_failure(title, body_text, current_url):
    """
    Guess why a Scribd embed showed no pages, from what the page displays.

    Returns:
        A short human-readable reason.
    """
    title = (title or "").lower()
    text = (body_text or "").lower()
    current_url = (current_url or "").lower()
    combined = f"{title}\n{text}"

    if any(
        marker in combined
        for marker in (
            "just a moment",
            "checking your browser",
            "verify you are human",
            "attention required",
            "cf-chl",
            "enable javascript and cookies",
        )
    ):
        return (
            "Scribd showed a bot check (Cloudflare). This usually happens on "
            "VPS or data-centre IP addresses. Try from a home connection, a "
            "residential proxy, or visible mode with SCRIBD_HEADLESS=0."
        )

    if any(marker in combined for marker in ("access denied", "403 forbidden", "blocked")):
        return (
            "Scribd denied access from this network. VPS and data-centre IP "
            "addresses are often blocked."
        )

    if any(
        marker in combined
        for marker in (
            "document not found",
            "can't display this document",
            "page not found",
            "404",
            "no longer available",
            "has been removed",
        )
    ):
        return "The document was not found. It may have been deleted or made private."

    if "secret_password" in current_url:
        return "The secret_password in this shared link may be wrong or expired."

    if "private" in combined:
        return (
            "The document may be private. Use the full shared link, including "
            "its secret_password parameter."
        )

    if "/login" in current_url or "log in" in combined or "sign in" in combined:
        return "Scribd redirected to a login page. This document may require an account."

    return (
        "The Scribd viewer did not load any pages. The network may be slow, "
        "or Scribd may be blocking this IP. Try increasing "
        "SCRIBD_DOCUMENT_READY_TIMEOUT or running with SCRIBD_HEADLESS=0."
    )


def diagnose_load_failure(driver, debug_basename=None):
    """
    Build a detailed error message when no document pages were detected.

    Optionally saves a screenshot and the page HTML next to the output so the
    user can see what Scribd actually served.
    """
    try:
        title = driver.title
        current_url = driver.current_url
        body_text = driver.execute_script(
            "return document.body ? document.body.innerText.slice(0, 4000) : '';"
        )
    except WebDriverException:
        title, current_url, body_text = "", "", ""

    reason = classify_load_failure(title, body_text, current_url)
    lines = [
        "No printable document pages were detected.",
        f"  Reason: {reason}",
        f"  Page title: {title!r}",
        f"  Page URL: {redact_url(current_url)}",
    ]

    if debug_basename:
        try:
            screenshot_path = f"{debug_basename}.png"
            html_path = f"{debug_basename}.html"
            driver.save_screenshot(screenshot_path)
            with open(html_path, "w", encoding="utf-8") as handle:
                handle.write(driver.page_source)
            lines.append(f"  Debug screenshot: {os.path.abspath(screenshot_path)}")
            lines.append(f"  Debug HTML: {os.path.abspath(html_path)}")
        except (OSError, WebDriverException) as error:
            lines.append(f"  Could not save debug files: {error}")

    return "\n".join(lines)

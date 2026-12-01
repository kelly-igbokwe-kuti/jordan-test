#!/usr/bin/env python3
"""One-shot browser capture of the public AnimeMax frontend.

Purposefully low traffic: 12s startup pause, 0.8s between same-origin browser
requests, bounded request budget, no retries, stop on HTTP 429 or 403.
Preserves exact public HTML, CSS, JS, fonts and images as received.
Does not collect API response bodies, account data, media or credentials.
"""
import asyncio
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from playwright.async_api import async_playwright

SOURCE = "https://animemax-nu.vercel.app/"
HOST = "animemax-nu.vercel.app"
ROOT = Path("site")
REPORTS = Path("reports")
STARTUP_DELAY_SECONDS = 12
MIN_INTERVAL_SECONDS = 0.8
MAX_SITE_REQUESTS = 170
MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 100 * 1024 * 1024
MAX_COUNT = 1250
STATIC_EXT = {".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".gif",
              ".svg", ".webp", ".avif", ".ico", ".woff", ".woff2", ".ttf",
              ".otf", ".wasm", ".webmanifest", ".txt"}
BLOCKED_PARTS = {"api", "auth", "login", "logout", "session", "token",
                 "profile", "account", "user", "private", "graphql",
                 "watch", "stream", "play", "video", "payment", "billing"}


def target_for(url, resource_type):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != HOST:
        return None
    path = unquote(parsed.path)
    if not path.startswith("/") or "\\" in path or len(path) > 400:
        return None
    parts = path.split("/")[1:]
    if any(x in (".", "..") or x.lower() in BLOCKED_PARTS or x.startswith(".")
           for x in parts if x):
        return None
    if path == "/" and resource_type == "document":
        return ROOT / "index.html"
    if not re.fullmatch(r"/[A-Za-z0-9_@.+/%=-]*", path):
        return None
    if resource_type == "document":
        # Document-only paths are recorded as HTML, never API responses.
        if path.endswith("/"):
            return ROOT / path.lstrip("/") / "index.html"
        if path.lower().endswith((".html", ".htm")):
            return ROOT / path.lstrip("/")
        return None
    if Path(path).suffix.lower() not in STATIC_EXT:
        return None
    return ROOT / path.lstrip("/")


async def capture():
    ROOT.mkdir(exist_ok=True)
    REPORTS.mkdir(exist_ok=True)
    report = {
        "source": SOURCE, "captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "attempts": 1, "initial_pause_seconds": STARTUP_DELAY_SECONDS,
        "min_request_interval_seconds": MIN_INTERVAL_SECONDS,
        "max_site_requests": MAX_SITE_REQUESTS,
        "browser_status": None, "source_headers": {},
        "origin_requests": 0, "files": {}, "skipped": [],
        "js_errors": [], "request_failures": [],
        "scope": "One browser navigation, unauthenticated public frontend assets only. No retries, APIs, sessions, streaming or rate-limit bypass."
    }
    file_lock = asyncio.Lock()
    request_lock = asyncio.Lock()
    pending = []
    last_request_at = 0.0
    total_bytes = 0

    async def throttle_request(route):
        nonlocal last_request_at
        req = route.request
        u = urlsplit(req.url)
        if u.hostname != HOST:
            # Browser defaults for third-party resources. Do not copy their responses.
            await route.continue_()
            return
        if req.method != "GET":
            await route.abort()
            return
        if req.resource_type in ("media", "websocket", "eventsource"):
            await route.abort()
            return
        p = unquote(u.path)
        if any(x.lower() in BLOCKED_PARTS for x in p.split("/") if x):
            await route.abort()
            return
        async with request_lock:
            if report["origin_requests"] >= MAX_SITE_REQUESTS:
                await route.abort()
                return
            now = time.monotonic()
            hold = last_request_at + MIN_INTERVAL_SECONDS - now
            if hold > 0:
                await asyncio.sleep(hold)
            last_request_at = time.monotonic()
            report["origin_requests"] += 1
            await route.continue_()

    async def capture_response(response):
        nonlocal total_bytes
        try:
            req = response.request
            if response.status not in (200,) or req.method != "GET":
                return
            if req.resource_type not in {"document", "script", "stylesheet", "font", "image", "other"}:
                return
            destination = target_for(response.url, req.resource_type)
            if destination is None:
                return
            length = response.headers.get("content-length")
            if length and int(length) > MAX_FILE:
                return
            content = await response.body()
            if not content or len(content) > MAX_FILE:
                return
            if req.resource_type != "document" and content[:100].lstrip().lower().startswith((b"<!doctype", b"<html")):
                return
            async with file_lock:
                if destination.exists() or total_bytes + len(content) > MAX_TOTAL or len(report["files"]) >= MAX_COUNT:
                    return
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(content)
                total_bytes += len(content)
                report["files"][str(destination)] = {
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "url_path": urlsplit(response.url).path
                }
        except Exception as exc:
            if len(report["skipped"]) < 40:
                report["skipped"].append({
                    "path": urlsplit(response.url).path[:160],
                    "error": f"{type(exc).__name__}: {str(exc)[:120]}"
                })

    print("DELIBERATE_PAUSE", STARTUP_DELAY_SECONDS, "seconds before the one source navigation", flush=True)
    await asyncio.sleep(STARTUP_DELAY_SECONDS)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1440, "height": 900}, locale="en-US",
            service_workers="block"
        )
        await context.route("**/*", throttle_request)
        page = await context.new_page()
        page.on("response", lambda r: pending.append(asyncio.create_task(capture_response(r))))
        page.on("pageerror", lambda e: report["js_errors"].append(str(e)[:250]) if len(report["js_errors"]) < 20 else None)
        page.on("requestfailed", lambda r: report["request_failures"].append({
            "path": urlsplit(r.url).path[:140],
            "failure": r.failure[:100] if r.failure else "failed"
        }) if len(report["request_failures"]) < 40 else None)
        try:
            response = await page.goto(SOURCE, wait_until="domcontentloaded", timeout=55000)
            report["browser_status"] = response.status if response else None
            if response:
                report["source_headers"] = {
                    k:v for k,v in response.headers.items()
                    if k.lower() in {"server","content-type","x-vercel-id","retry-after","cache-control"}
                }
            if report["browser_status"] in (403, 429):
                report["note"] = "Source denied/rate-limited this single browser navigation. No retries made."
            elif report["browser_status"] != 200:
                report["note"] = "Source did not respond with normal HTTP 200."
            else:
                await page.wait_for_timeout(13000)
                report["page"] = await page.evaluate("""() => ({
                  title:document.title,
                  path:location.pathname,
                  text:(document.body?.innerText||"").slice(0,800),
                  scripts:document.querySelectorAll('script[src]').length,
                  stylesheets:document.querySelectorAll('link[rel=stylesheet]').length,
                  images:document.images.length,
                  elements:document.body?.querySelectorAll('*').length||0
                })""")
                await page.screenshot(path=str(REPORTS / "source-preview.png"), timeout=18000)
        except Exception as exc:
            report["browser_error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
        finally:
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            await context.close()
            await browser.close()

    report["captured_files"] = len(report["files"])
    report["captured_bytes"] = total_bytes
    (REPORTS / "capture-retry.json").write_text(json.dumps(report,indent=2,ensure_ascii=False))
    print("CAPTURE_RESULT", json.dumps({
        "browser_status": report["browser_status"],
        "site_requests": report["origin_requests"],
        "captured_files": report["captured_files"],
        "captured_bytes": report["captured_bytes"],
        "source_headers": report["source_headers"],
        "page": report.get("page"),
        "note": report.get("note"),
        "browser_error": report.get("browser_error")
    },ensure_ascii=False),flush=True)


if __name__ == "__main__":
    asyncio.run(capture())

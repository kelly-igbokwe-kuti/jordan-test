#!/usr/bin/env python3
"""Unauthenticated public frontend capture of the exact AnimeMax deployment.

No retries, proxy rotation, alternate hosts, anti-bot circumvention, login,
API harvesting or video/stream capture. HTTP 429 means stop.
"""
import asyncio
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

from playwright.async_api import async_playwright

SOURCE = "https://animemax-nu.vercel.app/"
HOST = "animemax-nu.vercel.app"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
ROOT = Path("site")
REPORTS = Path("reports")
MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 100 * 1024 * 1024
MAX_COUNT = 1250
STATIC_EXT = {".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".gif",
              ".svg", ".webp", ".avif", ".ico", ".woff", ".woff2", ".ttf",
              ".otf", ".wasm", ".webmanifest", ".txt"}
BLOCKED_PARTS = {"api", "auth", "login", "logout", "session", "token",
                 "profile", "account", "user", "private", "graphql",
                 "watch", "stream", "play", "video", "payment", "billing"}


def target_for(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != HOST:
        return None
    path = unquote(parsed.path)
    if not path.startswith("/") or "\\" in path or len(path) > 400:
        return None
    parts = path.split("/")[1:]
    if any(x in (".", "..") or x.lower() in BLOCKED_PARTS or x.startswith(".") for x in parts if x):
        return None
    if path == "/":
        return ROOT / "index.html"
    if not re.fullmatch(r"/[A-Za-z0-9_@.+/%=-]*", path):
        return None
    if Path(path).suffix.lower() not in STATIC_EXT:
        return None
    return ROOT / path.lstrip("/")


async def browser_capture(report):
    results = report["files"]
    skipped = report["skipped"]
    total = sum(v["bytes"] for v in results.values())
    lock = asyncio.Lock()
    tasks = []

    async def save_response(response):
        nonlocal total
        try:
            request = response.request
            if request.method != "GET" or response.status != 200:
                return
            path = target_for(response.url)
            if path is None or path == ROOT / "index.html":
                return
            if request.resource_type not in {"script", "stylesheet", "font", "image", "other"}:
                return
            if path.exists():
                return
            length = response.headers.get("content-length")
            if length and int(length) > MAX_FILE:
                return
            data = await response.body()
            if not data or len(data) > MAX_FILE:
                return
            # Avoid storing unexpected HTML challenge/error as a JS/CSS image asset.
            if data[:80].lstrip().lower().startswith((b"<!doctype", b"<html")):
                return
            async with lock:
                if path.exists() or total + len(data) > MAX_TOTAL or len(results) >= MAX_COUNT:
                    return
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                total += len(data)
                results[str(path)] = {
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "url_path": urlsplit(response.url).path
                }
        except Exception as exc:
            if len(skipped) < 70:
                skipped.append({"path": urlsplit(response.url).path, "error": str(exc)[:140]})

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(
            user_agent=UA, viewport={"width": 1440, "height": 900},
            locale="en-US", service_workers="block"
        )
        page = await context.new_page()
        page.on("response", lambda r: tasks.append(asyncio.create_task(save_response(r))))
        page.on("pageerror", lambda e: report["js_errors"].append(str(e)[:250]) if len(report["js_errors"]) < 20 else None)
        page.on("requestfailed", lambda r: report["request_failures"].append({
            "path": urlsplit(r.url).path[:160],
            "failure": r.failure[:100] if r.failure else "failed"
        }) if len(report["request_failures"]) < 30 else None)
        try:
            response = await page.goto(SOURCE, wait_until="domcontentloaded", timeout=35000)
            report["browser_status"] = response.status if response else None
            if report["browser_status"] in (403, 429):
                report["note"] = "Source denied browser request; stopped without retries."
                return
            if report["browser_status"] != 200:
                report["note"] = "Browser did not receive normal HTTP 200 page."
                return
            await page.wait_for_timeout(6500)
            report["page"] = await page.evaluate("""() => ({
              title:document.title,
              path:location.pathname,
              text:(document.body?.innerText||"").slice(0,800),
              scripts:document.querySelectorAll('script[src]').length,
              stylesheets:document.querySelectorAll('link[rel=stylesheet]').length,
              imageCount:document.images.length,
              bodyElements:document.body?.querySelectorAll('*').length||0
            })""")
            await page.screenshot(path=str(REPORTS / "source-preview.png"), timeout=18000)
        except Exception as exc:
            report["browser_error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
        finally:
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            await context.close()
            await browser.close()


def initial_get(report):
    req = Request(SOURCE, headers={"User-Agent": UA, "Accept": "text/html"})
    try:
        with urlopen(req, timeout=30) as response:
            report["initial_status"] = response.status
            report["source_headers"] = {
                k: v for k, v in response.headers.items()
                if k.lower() in ("server", "content-type", "x-vercel-id", "retry-after", "cache-control")
            }
            if response.status != 200:
                report["note"] = "Non-200 source response; no retries."
                return False
            content = response.read(8 * 1024 * 1024 + 1)
            if not content or len(content) > 8 * 1024 * 1024:
                report["note"] = "Response exceeds HTML capture size limit."
                return False
            if not content.lstrip().lower().startswith((b"<!doctype", b"<html")):
                report["note"] = "Response was not recognizable HTML."
                return False
            ROOT.mkdir(parents=True, exist_ok=True)
            dest = ROOT / "index.html"
            dest.write_bytes(content)
            report["files"][str(dest)] = {
                "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(),
                "url_path": "/"
            }
            return True
    except HTTPError as exc:
        report["initial_status"] = exc.code
        report["source_headers"] = {
            k: v for k, v in exc.headers.items()
            if k.lower() in ("server", "content-type", "x-vercel-id", "retry-after")
        }
        report["note"] = (
            "HTTP 429: source requested rate limiting; stopped without retrying."
            if exc.code == 429 else
            f"HTTP {exc.code}: not accessible, no retries."
        )
        return False
    except (URLError, TimeoutError) as exc:
        report["note"] = f"Connection failure: {str(exc)[:250]}"
        return False


async def main():
    REPORTS.mkdir(exist_ok=True)
    report = {
        "source": SOURCE, "captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "initial_status": None, "browser_status": None, "files": {}, "skipped": [],
        "js_errors": [], "request_failures": [],
        "scope": "Public unauthenticated frontend only; original files unchanged; no APIs, credentials or streams"
    }
    if initial_get(report):
        await browser_capture(report)
    report["captured_files"] = len(report["files"])
    report["captured_bytes"] = sum(x["bytes"] for x in report["files"].values())
    (REPORTS / "capture-retry.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print("CAPTURE_RESULT", json.dumps({
        "initial_status": report["initial_status"],
        "browser_status": report["browser_status"],
        "captured_files": report["captured_files"],
        "captured_bytes": report["captured_bytes"],
        "page": report.get("page"),
        "note": report.get("note")
    }), flush=True)


if __name__ == "__main__":
    asyncio.run(main())

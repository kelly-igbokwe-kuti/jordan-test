# AnimeMax frontend capture study

Target: https://animemax-nu.vercel.app/

## Current status: capture blocked by source rate limit

**The original AnimeMax website is not yet copied into this repository.** Two legitimate, unauthenticated GitHub Actions fetches on December 1, 2026 returned **HTTP 429 (Too Many Requests)**, including the follow-up at 14:04 UTC (run [46663092283](https://github.com/kelly-igbokwe-kuti/jordan-test/actions/runs/46663092283)). The second script stopped without retries, and **zero original frontend files** were obtained. A separate direct lookup also failed to retrieve the page. See [`reports/source-access-2026-12-01.json`](reports/source-access-2026-12-01.json).

We have **not** created a lookalike or invented frontend to hide this missing source. This repository contains the capture workflow and an offline importer for original browser-saved files.

## Import a browser-saved snapshot you are authorized to reproduce

The preferred input is the original website's build output (if you control it) or a logged-out browser's **Save Page, Complete** HTML plus companion assets folder, compressed into one ZIP.

```bash
python tools/import_public_snapshot.py /path/to/saved-page.zip --output site
python -m http.server 8765 --directory site
```

Open `http://127.0.0.1:8765/` to inspect the result.

The offline importer also accepts a **sanitized** `.har` with response bodies when you are authorized to copy the resources:

```bash
python tools/import_public_snapshot.py /path/to/sanitized.har --output site
```

**Important:** Raw HAR files can contain cookies, tokens, private URLs, and other account information. Do not commit or share an unsanitized HAR. Capture while logged out, scrub sensitive material first, and inspect resulting files before sharing. The importer extracts only same-origin public frontend GET response bodies; it does not copy requests, credentials, streaming media, or APIs.

The importer preserves the source filenames and paths where available, adds an `index.html` entrypoint if the saved HTML has another filename, and writes `site/IMPORT-REPORT.json`. This is a snapshot importer, not a way to bypass a website's rate limiting, authentication, copyright, or streaming restrictions.

## December 1, 2026: low-traffic retry

After several hours, we ran another capture using a **single Chromium navigation** with a **12-second initial delay** and an enforced **0.8-second minimum interval between same-origin requests**. The first request immediately received **HTTP 429**, with **no `Retry-After` response header**. Total requests to the source: **1**. Captured original HTML/assets: **0**. The workflow exited successfully and preserved the full status and headers in [`reports/capture-retry.json`](reports/capture-retry.json).

This demonstrates that simply slowing requests did not resolve the problem; the exact cause still needs confirmation from the site owner's Vercel Firewall or application logs. Do not retry repeatedly against this response. The capture workflow has been returned to manual-only execution.

## Deep original-source reconstruction (new)

For **owner-approved** browser exports or original static-build output, the extended offline assembler can merge multiple inputs, verify file hashes, reconstruct original paths (including Next.js `_next/static` assets), detect duplicate-content conflicts, and report missing CSS/JS/image/font references. It does **not** make requests to AnimeMax or hide its HTTP 429 rate limit.

```bash
# Repeat --input to combine any number of owner-provided exports:
python tools/assemble_original.py \
  --input /path/to/clean-public.har \
  --input /path/to/browser-complete.zip \
  --input /path/to/vercel-static-build \
  --output site --report reports/assembly.json

# Preview the original files that were supplied:
python -m http.server 8765 --directory site
```

The Vercel build input can be the contents of `.vercel/output/static`, or an exported static site's `out/` or `dist/`. The importer accepts publicly distributable assets only. It doesn't copy private Next.js server functions, streaming media, account sessions, or credentials. Sanitizing a HAR before importing it is still essential.

The CI workflow `.github/workflows/verify-assembly.yml` tested ZIP + HAR assembly, SHA-preserving byte copying, path protection, a Next.js chunk, a Vercel-style static folder, and the missing-dependency report, without making requests to the target. Result: **passed**.

**Important:** A finished 1:1 reproduction is not possible with no source HTML, assets, or build output. The site owner can grant access to the original repository or provide a static build snapshot and authorize publication in this public repository.

## Accuracy limitations

- Browser Save Page does **not** necessarily save all dynamically fetched JavaScript chunks, fonts, images, APIs, or client-side routes.
- The frontend can depend on live backends and third-party hosts that a static copy cannot reproduce.
- Without actual source files, layout and behavior fidelity cannot be verified.
- Media playback, personal data, protected video, and authentication are deliberately outside the captured study.

## Ownership and publication

**This GitHub repository is currently public.** Public accessibility of someone else's HTML, CSS, JS, artwork, or video does not grant redistribution rights. Only publish original or explicitly licensed files; keep private-study captures in an access-controlled repository and preserve original ownership notices. Do not run repeated automated retries against a site returning HTTP 429.

The capture workflow is preserved under `.github/workflows/capture.yml` but now requires manual dispatch. It does **not** retry a 429 automatically and records diagnostics even when `site/` does not exist. Don't repeatedly dispatch it while the site is rate-limited. If you have the owner's source repository or an exported build, that is the most faithful route.

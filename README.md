# AnimeMax frontend capture study

Target: https://animemax-nu.vercel.app/

## Current status: capture blocked by source rate limit

**The original AnimeMax website is not yet copied into this repository.** The existing `.github/workflows/capture.yml` workflow attempted an unauthenticated public frontend fetch on December 1, 2026 and received **HTTP 429 (Too Many Requests)** from the source site. The workflow exited before creating a `site/` snapshot. A separate direct lookup could not retrieve the page either.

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

## Accuracy limitations

- Browser Save Page does **not** necessarily save all dynamically fetched JavaScript chunks, fonts, images, APIs, or client-side routes.
- The frontend can depend on live backends and third-party hosts that a static copy cannot reproduce.
- Without actual source files, layout and behavior fidelity cannot be verified.
- Media playback, personal data, protected video, and authentication are deliberately outside the captured study.

## Ownership and publication

**This GitHub repository is currently public.** Public accessibility of someone else's HTML, CSS, JS, artwork, or video does not grant redistribution rights. Only publish original or explicitly licensed files; keep private-study captures in an access-controlled repository and preserve original ownership notices. Do not run repeated automated retries against a site returning HTTP 429.

The original capture attempt is preserved for diagnosis under `.github/workflows/capture.yml`, but it should not be repeatedly dispatched while rate-limited.

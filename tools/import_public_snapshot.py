#!/usr/bin/env python3
"""Import an authorized, logged-out AnimeMax browser snapshot without network requests.

Supports a browser 'Save Page, Complete' ZIP or a HAR with embedded response bodies.
This tool never imports cookies, request headers, recorded authentication, or APIs.
Only import material you own or have permission to reproduce, especially for
public GitHub repositories.
"""

import argparse
import base64
import json
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit, unquote
from zipfile import ZipFile

SOURCE_HOST = 'animemax-nu.vercel.app'
ALLOWED_EXT = {
    '.html', '.htm', '.js', '.mjs', '.css', '.svg', '.png', '.jpg', '.jpeg',
    '.webp', '.avif', '.gif', '.ico', '.woff', '.woff2', '.ttf', '.otf', '.webmanifest',
    '.wasm', '.json', '.txt'
}
DENIED_COMPONENTS = {
    '.git', '.vercel', '.env', 'api', 'auth', 'login', 'logout', 'session',
    'token', 'secret', 'private', 'profile', 'account', 'user', 'watch',
    'stream', 'graphql', 'payment', 'billing'
}
MAX_FILES = 4000
MAX_BYTES = 250 * 1024 * 1024
MAX_FILE_BYTES = 20 * 1024 * 1024


def clean_rel_path(value):
    """Reject unsafe, sensitive, hidden and non-frontend resource paths."""
    value = unquote(value).replace('\\', '/')
    path = PurePosixPath(value.strip('/'))
    if not value or value.startswith(('/', './', '../')) or '..' in path.parts:
        return None
    if not path.parts or any(p.startswith('.') or p.lower() in DENIED_COMPONENTS for p in path.parts):
        return None
    if path.suffix.lower() not in ALLOWED_EXT:
        return None
    return path


def add_file(root, relative, payload, result):
    path = clean_rel_path(relative)
    if path is None or not payload or len(payload) > MAX_FILE_BYTES:
        result['skipped'] += 1
        return
    if len(result['files']) >= MAX_FILES or result['bytes'] + len(payload) > MAX_BYTES:
        result['skipped'] += 1
        return
    dest = root.joinpath(*path.parts)
    if dest.exists():
        result['skipped'] += 1
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)
    result['files'].append(path.as_posix())
    result['bytes'] += len(payload)


def import_zip(source, root, result):
    with ZipFile(source) as archive:
        regular = [item for item in archive.infolist() if not item.is_dir()]
        if len(regular) > MAX_FILES * 3:
            raise ValueError('Too many files in archive')
        # Strip only a common archive enclosing folder; keep the Saved Page
        # companion assets directory next to its original HTML.
        paths = [PurePosixPath(i.filename.replace('\\', '/')) for i in regular]
        prefix = paths[0].parts[0] if paths and all(len(p.parts) > 1 and p.parts[0] == paths[0].parts[0] for p in paths) else None
        for item, path in zip(regular, paths):
            if item.file_size > MAX_FILE_BYTES or item.file_size <= 0:
                result['skipped'] += 1
                continue
            # Ignore archive symlinks (Unix mode 0120000).
            if (item.external_attr >> 16) & 0o170000 == 0o120000:
                result['skipped'] += 1
                continue
            name = '/'.join(path.parts[1:]) if prefix else '/'.join(path.parts)
            if clean_rel_path(name) is None:
                result['skipped'] += 1
                continue
            add_file(root, name, archive.read(item), result)
        candidates = sorted((p for p in root.glob('*.htm*') if p.is_file()), key=lambda p: len(p.name))
        index = root / 'index.html'
        if not index.exists() and candidates:
            index.write_bytes(candidates[0].read_bytes())
            result['entrypoint'] = candidates[0].name


def import_har(source, root, result):
    har = json.loads(source.read_text(encoding='utf-8'))
    entries = har.get('log', {}).get('entries', [])
    if len(entries) > 20000:
        raise ValueError('HAR contains too many entries')
    for item in entries:
        req = item.get('request', {})
        res = item.get('response', {})
        url = urlsplit(req.get('url', ''))
        if req.get('method') != 'GET' or url.hostname != SOURCE_HOST or url.scheme != 'https':
            result['skipped'] += 1
            continue
        if not 200 <= res.get('status', 0) < 300 or url.query:
            result['skipped'] += 1
            continue
        path = url.path
        if path == '/':
            relative = 'index.html'
        elif path.endswith('/'):
            relative = path.strip('/') + '/index.html'
        elif PurePosixPath(path).suffix:
            relative = path.lstrip('/')
        else:
            relative = path.lstrip('/') + '/index.html'
        if clean_rel_path(relative) is None:
            result['skipped'] += 1
            continue
        content = res.get('content', {})
        text = content.get('text')
        if not isinstance(text, str):
            result['skipped'] += 1
            continue
        try:
            payload = base64.b64decode(text, validate=True) if content.get('encoding') == 'base64' else text.encode('utf-8')
        except (ValueError, UnicodeEncodeError):
            result['skipped'] += 1
            continue
        add_file(root, relative, payload, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path, help='Saved Page ZIP or sanitized HAR (logged-out, only public resources)')
    parser.add_argument('--output', type=Path, default=Path('site'))
    args = parser.parse_args()
    if not args.capture.is_file():
        parser.error('Capture file not found')
    args.output.mkdir(parents=True, exist_ok=True)
    result = {'source': SOURCE_HOST, 'files': [], 'bytes': 0, 'skipped': 0, 'entrypoint': None}
    if args.capture.suffix.lower() == '.zip':
        import_zip(args.capture, args.output, result)
    elif args.capture.suffix.lower() == '.har':
        import_har(args.capture, args.output, result)
    else:
        parser.error('Use a .zip of a Saved Complete Page or a sanitized .har file')
    report = args.output / 'IMPORT-REPORT.json'
    report.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(f"Imported {len(result['files'])} public frontend files, {result['bytes']} bytes. Skipped {result['skipped']}.")
    print(f'Output: {args.output.resolve()}; report: {report}')
    if not (args.output / 'index.html').exists():
        print('No root HTML was included. This is an incomplete frontend capture.')


if __name__ == '__main__':
    main()

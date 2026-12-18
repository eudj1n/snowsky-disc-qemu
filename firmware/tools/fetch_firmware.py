#!/usr/bin/env python3
"""Fetch a private HTTPS URL without printing it; extract only selected rootfs chunks.

The URL is either a ZIP update package or, ending in '/', an OTA package directory
whose md5_file_info.txt lists its files (V2.73 has no ZIP). The assembled/decrypted
payload is checked against a pinned digest before unsquashfs or execution.
Wrapper/recovery/kernel contents are not trusted/used.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
import urllib.parse
import urllib.request
import zipfile
from firmware.profile import DEFAULT_VERSION, load_profile, available_versions

MAX_DOWNLOAD = 1024 * 1024 * 1024
MAX_CHUNK = 4 * 1024 * 1024
MAX_LISTING = 1024 * 1024


def https_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('An HTTPS URL without embedded credentials is required')
    return url


class HTTPSRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, https_url(newurl))


def chunk_pattern(profile, prefix=r'(?:[^/]+/)*'):
    return re.compile(prefix + r'main_os/ota_v' + str(profile['main_os_version']) +
                      r'/(rootfs\.squashfs\.(\d{4})\.[0-9a-fA-F]{64}\.enc)')


def empty_destination(destination):
    destination = Path(destination)
    if not destination.is_dir() or any(destination.iterdir()):
        raise ValueError('Destination must be an existing empty directory')
    return destination


def extract_chunks(archive, destination, version=DEFAULT_VERSION):
    profile = load_profile(version)
    pattern = chunk_pattern(profile)
    destination = empty_destination(destination)
    with zipfile.ZipFile(archive) as package:
        selected = {}
        for entry in package.infolist():
            match = pattern.fullmatch(entry.filename)
            if not match:
                continue
            index = int(match[2])
            if index in selected or entry.file_size > MAX_CHUNK:
                raise ValueError('Duplicate or oversized rootfs chunk')
            selected[index] = (entry, match[1])
        if set(selected) != set(range(profile['rootfs_chunks'])):
            raise ValueError('Rootfs chunk count does not match selected profile')
        for entry, name in selected.values():
            # Flatten to a regex-validated basename; never extract archive paths/symlinks.
            with package.open(entry) as source, (destination / name).open('xb') as target:
                shutil.copyfileobj(source, target)


def select_package_chunks(listing, version=DEFAULT_VERSION):
    """Map chunk index -> (md5, package path, basename) from md5_file_info.txt."""
    profile = load_profile(version)
    pattern = chunk_pattern(profile, prefix='')
    selected = {}
    for line in listing.decode('ascii').splitlines():
        fields = line.split()
        if len(fields) != 2 or not (match := pattern.fullmatch(fields[1])):
            continue
        index = int(match[2])
        if index in selected or not re.fullmatch(r'[0-9a-f]{32}', fields[0]):
            raise ValueError('Duplicate or malformed rootfs chunk entry')
        selected[index] = (fields[0], fields[1], match[1])
    if set(selected) != set(range(profile['rootfs_chunks'])):
        raise ValueError('Rootfs chunk count does not match selected profile')
    return selected


def fetch_package(base, destination, version, get):
    """Download only the listed rootfs chunks of an OTA package directory."""
    destination = empty_destination(destination)
    selected = select_package_chunks(get(base + 'md5_file_info.txt', MAX_LISTING), version)
    for digest, path, name in selected.values():
        data = get(base + urllib.parse.quote(path), MAX_CHUNK)
        if hashlib.md5(data).hexdigest() != digest:
            raise ValueError('Rootfs chunk does not match its listed MD5')
        with (destination / name).open('xb') as target:
            target.write(data)


def fetch(url, destination, version=DEFAULT_VERSION):
    opener = urllib.request.build_opener(HTTPSRedirect())

    def stream(target, limit, sink):
        request = urllib.request.Request(https_url(target), headers={'User-Agent': 'snowsky-disc-qemu-ci'})
        size = 0
        with opener.open(request, timeout=60) as response:
            while block := response.read(1024 * 1024):
                size += len(block)
                if size > limit:
                    raise ValueError('Download exceeds limit')
                sink(block)

    if urllib.parse.urlsplit(https_url(url)).path.endswith('/'):
        def get(target, limit):
            parts = []
            stream(target, limit, parts.append)
            return b''.join(parts)
        fetch_package(url, destination, version, get)
        return
    with tempfile.TemporaryFile() as archive:
        stream(url, MAX_DOWNLOAD, archive.write)
        archive.seek(0)
        extract_chunks(archive, destination, version)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--version', default=DEFAULT_VERSION, choices=available_versions())
    args = parser.parse_args()
    # Pop so any later subprocess cannot inherit the URL. Never render an exception
    # originating in urllib: even its message/traceback can contain a signed URL.
    profile = load_profile(args.version)
    secret = profile['url_secret']
    url = os.environ.pop('FIRMWARE_URL', '') or os.environ.pop(secret, '')
    # The workflow may provide both versions; never retain the unused URL either.
    for name in [key for key in os.environ if re.fullmatch(r'FIRMWARE_V\d+_URL', key)]:
        os.environ.pop(name, None)
    if not url:
        parser.exit(1, f'{secret} secret is missing\n')
    try:
        fetch(url, args.destination, args.version)
    except Exception:
        parser.exit(1, 'Firmware download/extraction failed (details suppressed to protect the URL)\n')
    print(f'Extracted {profile["rootfs_chunks"]} rootfs chunks for V{args.version}; payload SHA-256 verification follows before unpacking.')


if __name__ == '__main__':
    main()

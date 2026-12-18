import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from firmware.tools.fetch_firmware import extract_chunks, fetch_package, https_url, main


def archive(indices=range(85), extra=None):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as package:
        for index in indices:
            package.writestr(f'update/main_os/ota_v240/rootfs.squashfs.{index:04d}.{"a" * 64}.enc', b'test')
        if extra:
            package.writestr(*extra)
    data.seek(0)
    return data


class FirmwareCITests(unittest.TestCase):
    def test_only_expected_chunks_are_extracted(self):
        with tempfile.TemporaryDirectory() as directory:
            extract_chunks(archive(extra=('../../outside', b'bad')), directory, '2.40')
            self.assertEqual(len(list(Path(directory).iterdir())), 85)
            self.assertTrue(all(p.name.startswith('rootfs.squashfs.') for p in Path(directory).iterdir()))

    def test_incomplete_archive_rejected_before_write(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                extract_chunks(archive(range(84)), directory, '2.40')
            self.assertFalse(list(Path(directory).iterdir()))

    def test_duplicate_index_rejected(self):
        extra = ('other/main_os/ota_v240/rootfs.squashfs.0000.' + 'b' * 64 + '.enc', b'bad')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                extract_chunks(archive(extra=extra), directory, '2.40')

    def test_existing_destination_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            existing = Path(directory) / 'keep'
            existing.write_bytes(b'user data')
            with self.assertRaises(ValueError):
                extract_chunks(archive(), directory, '2.40')
            self.assertEqual(existing.read_bytes(), b'user data')

    def test_https_only_without_credentials(self):
        for url in ('http://example.com/file', 'file:///tmp/file', 'https://a:b@example.com/file'):
            with self.assertRaises(ValueError):
                https_url(url)
        self.assertEqual(https_url('https://example.com/?token=test'), 'https://example.com/?token=test')

    def test_download_errors_do_not_print_secret(self):
        output = io.StringIO()
        with patch('sys.argv', ['fetch', '/tmp/unused', '--version', '2.57']), patch('sys.stderr', output), \
             patch.dict('os.environ', {'FIRMWARE_V257_URL': 'https://private.invalid/secret'}), \
             patch('firmware.tools.fetch_firmware.fetch', side_effect=ValueError('https://private.invalid/secret')):
            with self.assertRaises(SystemExit) as result:
                main()
        self.assertEqual(result.exception.code, 1)
        self.assertNotIn('private.invalid', output.getvalue())
        self.assertNotIn('/secret', output.getvalue())

    def test_manifest_matches_extractor(self):
        root = Path(__file__).resolve().parents[2]
        manifest = json.loads((root / 'firmware/v2.40.json').read_text())
        inventory = json.loads((root / 'firmware/inventory/v2.40.json').read_text())
        self.assertEqual(manifest['rootfs_sha256'], inventory['rootfs']['sha256'])
        self.assertEqual(manifest['rootfs_chunks'], 85)

    def test_v257_uses_its_own_directory_and_count(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as package:
            for index in range(77):
                package.writestr(f'update/main_os/ota_v257/rootfs.squashfs.{index:04d}.{"a" * 64}.enc', b'test')
        data.seek(0)
        with tempfile.TemporaryDirectory() as directory:
            extract_chunks(data, directory, '2.57')
            self.assertEqual(len(list(Path(directory).iterdir())), 77)

    def test_v240_archive_cannot_be_selected_as_v257(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                extract_chunks(archive(), directory, '2.57')
            self.assertFalse(list(Path(directory).iterdir()))

    def test_selected_generic_url_is_removed_before_download(self):
        env = {'FIRMWARE_URL': 'https://example.invalid/selected',
               'FIRMWARE_V240_URL': 'https://example.invalid/old',
               'FIRMWARE_V257_URL': 'https://example.invalid/current'}
        def download(url, destination, version):
            import os
            self.assertEqual(url, 'https://example.invalid/selected')
            self.assertEqual(version, '2.57')
            self.assertFalse(any(key in os.environ for key in env))
        with patch.dict('os.environ', env, clear=True), \
             patch('sys.argv', ['fetch', '/tmp/unused', '--version', '2.57']), \
             patch('firmware.tools.fetch_firmware.fetch', side_effect=download) as fetch:
            main()
            fetch.assert_called_once()


BASE = 'https://example.invalid/package/'


def package(count=78, extra=(), corrupt=None):
    """An OTA package directory as md5_file_info.txt plus files, keyed by URL."""
    files = {f'main_os/ota_v273/rootfs.squashfs.{index:04d}.{"b" * 64}.enc': bytes([index])
             for index in range(count)}
    files.update(dict(extra))
    lines = [f'{hashlib.md5(data).hexdigest()}  {path}' for path, data in files.items()]
    served = {BASE + path: data for path, data in files.items()}
    if corrupt is not None:
        served[BASE + f'main_os/ota_v273/rootfs.squashfs.{corrupt:04d}.{"b" * 64}.enc'] = b'changed'
    served[BASE + 'md5_file_info.txt'] = '\n'.join(lines).encode()
    requested = []

    def get(url, limit):
        requested.append(url)
        return served[url]
    return get, requested


class PackageDirectoryTests(unittest.TestCase):
    def test_only_listed_main_os_chunks_are_downloaded(self):
        get, requested = package(extra=[('recovery/ota_v18/rootfs.squashfs.0000.' + 'c' * 64 + '.enc', b'r'),
                                        ('main_os/ota_v273/xImage.0000.' + 'd' * 64 + '.enc', b'k')])
        with tempfile.TemporaryDirectory() as directory:
            fetch_package(BASE, directory, '2.73', get)
            self.assertEqual(len(list(Path(directory).iterdir())), 78)
        self.assertEqual(len(requested), 79)
        self.assertFalse(any('recovery' in url or 'xImage' in url for url in requested))

    def test_md5_mismatch_is_rejected(self):
        get, _ = package(corrupt=5)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            fetch_package(BASE, directory, '2.73', get)

    def test_incomplete_listing_is_rejected_before_download(self):
        get, requested = package(count=77)
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                fetch_package(BASE, directory, '2.73', get)
            self.assertFalse(list(Path(directory).iterdir()))
        self.assertEqual(requested, [BASE + 'md5_file_info.txt'])

    def test_other_version_listing_is_rejected(self):
        get, _ = package()
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            fetch_package(BASE, directory, '2.57', get)

import base64
import hashlib
import io
import json
import tarfile
import unittest
import zipfile
from unittest.mock import patch

import prepare_release as release

VERSION = "1.0.5"
ROOT = f"diffio-{VERSION}"
DIST = f"{ROOT}.dist-info"
WHEEL = f"{ROOT}-py3-none-any.whl"
SOURCE = f"{ROOT}.tar.gz"


def wheel(data=b"code", generator="one", reverse=False, corrupt=False):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        rows = [f"{DIST}/RECORD,,"]
        for path, value in (
            ("diffio/client.py", data),
            (f"{DIST}/METADATA", b"Name: diffio\nVersion: 1.0.5\n"),
            (f"{DIST}/WHEEL", f"Generator: {generator}\nTag: py3-none-any\n".encode()),
        ):
            archive.writestr(path, value)
            digest = base64.urlsafe_b64encode(hashlib.sha256(value).digest()).decode().rstrip("=")
            rows.append(f"{path},sha256={digest},{len(value)}")
        if reverse:
            rows.reverse()
        if corrupt:
            rows.pop()
        archive.writestr(f"{DIST}/RECORD", "\n".join(rows))
    return output.getvalue()


def source(extra=None):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for path, data in [("PKG-INFO", b"Name: diffio\nVersion: 1.0.5\n"), *(extra or [])]:
            entry = tarfile.TarInfo(f"{ROOT}/{path}")
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return output.getvalue()


def registry(raw):
    entries = [
        {
            "filename": name,
            "url": f"https://files.pythonhosted.org/packages/{name}",
            "yanked": False,
            "digests": {"sha256": hashlib.sha256(value).hexdigest()},
        }
        for name, value in raw.items()
    ]
    return {
        "info": {"name": "diffio", "version": VERSION},
        "urls": entries,
        "releases": {VERSION: entries},
    }


class ReleaseTests(unittest.TestCase):
    def test_ignore_generator_and_record_order_only(self):
        expected = release.wheel_files(wheel(), VERSION)
        self.assertEqual(
            expected, release.wheel_files(wheel(generator="other", reverse=True), VERSION)
        )
        self.assertNotEqual(expected, release.wheel_files(wheel(data=b"changed"), VERSION))
        with self.assertRaisesRegex(ValueError, "records"):
            release.wheel_files(wheel(corrupt=True), VERSION)

    def test_bad_source_paths(self):
        for path in ("PKG-INFO", "../other"):
            with self.assertRaises(ValueError):
                release.source_files(source([(path, b"extra")]), VERSION)

    def test_wheel_or_source_change_triggers_one_release(self):
        raw = {WHEEL: wheel(), SOURCE: source()}
        index = json.dumps(registry(raw))
        for whl, sdist, expected in (
            (wheel(generator="other"), source(), None),
            (wheel(data=b"edit"), source(), "1.0.6"),
            (wheel(), source([("README.md", b"new docs")]), "1.0.6"),
        ):
            candidate = {
                WHEEL: release.wheel_files(whl, VERSION),
                SOURCE: release.source_files(sdist, VERSION),
            }
            with (
                patch.object(release, "download", side_effect=[index, *raw.values()]),
                patch.object(release, "build", return_value=candidate) as build,
                patch.object(release, "stamp") as stamp,
                patch.object(
                    release.Path, "read_text", return_value='[project]\nversion = "1.0.0"'
                ),
            ):
                self.assertEqual(release.prepare(), (VERSION, expected))
                build.assert_called_once_with(VERSION)
                if expected:
                    stamp.assert_called_once_with(expected)
                else:
                    stamp.assert_not_called()

    def test_missing_or_unverifiable_package_cannot_publish(self):
        raw = {WHEEL: wheel(), SOURCE: source()}
        with (
            patch.object(release, "download", side_effect=TimeoutError()),
            self.assertRaises(TimeoutError),
        ):
            release.prepare()
        for index, payloads in (
            (registry({WHEEL: raw[WHEEL]}), []),
            (registry(raw), [raw[WHEEL], b"wrong archive"]),
            (registry(raw), [b"corrupt"]),
        ):
            with (
                patch.object(release, "download", side_effect=[json.dumps(index), *payloads]),
                self.assertRaises(ValueError),
            ):
                release.prepare()

    def test_honor_project_version_and_reject_existing_version(self):
        for versions in ({}, {"2.0.0": []}):
            with (
                patch.object(release, "published_package", return_value=(VERSION, {}, versions)),
                patch.object(release, "build", return_value={"new": b""}),
                patch.object(
                    release.Path, "read_text", return_value='[project]\nversion = "2.0.0"'
                ),
                patch.object(release, "stamp") as stamp,
            ):
                if versions:
                    with self.assertRaisesRegex(ValueError, "already exists"):
                        release.prepare()
                    stamp.assert_not_called()
                else:
                    self.assertEqual(release.prepare(), (VERSION, "2.0.0"))
                    stamp.assert_called_once_with("2.0.0")

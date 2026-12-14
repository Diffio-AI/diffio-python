"""Compare both distributions at the PyPI version before stamping a new release."""

import base64
import csv
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from bump_version import INIT, PYPROJECT, bump_version, parse_version, update_file

LIMIT = 16 * 1024 * 1024


def download(url):
    with urlopen(url, timeout=30) as response:
        data = response.read(LIMIT + 1)
        if response.geturl() != url or len(data) > LIMIT:
            raise ValueError("Unexpected PyPI response")
        return data


def filenames(value):
    parse_version(value)
    return {f"diffio-{value}-py3-none-any.whl", f"diffio-{value}.tar.gz"}


def check_path(name, files, size):
    if size > LIMIT or name in files or "\\" in name or set(name.split("/")) & {"", ".", ".."}:
        raise ValueError("Invalid distribution member")


def source_files(raw, value):
    files = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        for member in archive:
            if member.isdir():
                continue
            total += member.size
            check_path(member.name, files, total)
            if not member.isfile() or not member.name.startswith(f"diffio-{value}/"):
                raise ValueError("Unexpected source archive member")
            files[member.name] = (member.mode & 0o111, archive.extractfile(member).read())
    if f"diffio-{value}/PKG-INFO" not in files:
        raise ValueError("Missing source metadata")
    return files


def wheel_files(raw, value):
    folder = f"diffio-{value}.dist-info"
    record = f"{folder}/RECORD"
    files = {}
    total = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for member in archive.infolist():
            total += member.file_size
            mode = member.external_attr >> 16
            check_path(member.filename, files, total)
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                raise ValueError("Unexpected wheel member")
            files[member.filename] = (mode & 0o111, archive.read(member))

    # RECORD is derived from the other files. Verify it before ignoring its row order.
    rows = list(csv.reader(io.StringIO(files.pop(record)[1].decode())))
    expected = [[record, "", ""]]
    for name, (_, data) in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        expected.append([name, "sha256=" + digest, str(len(data))])
    if sorted(rows) != sorted(expected) or f"{folder}/METADATA" not in files:
        raise ValueError("Invalid wheel records")

    # A build backend update alone should not publish a new SDK.
    wheel = f"{folder}/WHEEL"
    mode, metadata = files[wheel]
    files[wheel] = mode, re.sub(rb"(?m)^Generator: .*\n", b"", metadata)
    return files


def contents(name, raw, value):
    return wheel_files(raw, value) if name.endswith(".whl") else source_files(raw, value)


def published_package():
    registry = json.loads(download("https://pypi.org/pypi/diffio/json"))
    latest = registry["info"]["version"]
    expected = filenames(latest)
    entries = registry["urls"]
    if (
        registry["info"]["name"] != "diffio"
        or len(entries) != len(expected)
        or {item["filename"] for item in entries} != expected
    ):
        raise ValueError("Expected one Diffio wheel and one source distribution")
    packages = {}
    for item in entries:
        name = item["filename"]
        url = urlsplit(item["url"])
        if (
            item["yanked"]
            or url.scheme != "https"
            or url.netloc != "files.pythonhosted.org"
            or url.path.split("/")[-1] != name
        ):
            raise ValueError("Unexpected PyPI distribution")
        raw = download(item["url"])
        if hashlib.sha256(raw).hexdigest() != item["digests"]["sha256"]:
            raise ValueError("PyPI archive integrity mismatch")
        packages[name] = contents(name, raw, latest)
    return latest, packages, registry["releases"]


def stamp(value):
    parse_version(value)
    update_file(PYPROJECT, r'^version = "[^"]+"$', f'version = "{value}"')
    update_file(INIT, r'^__version__ = "[^"]+"$', f'__version__ = "{value}"')


def build(value):
    stamp(value)
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([sys.executable, "-m", "build", "--outdir", folder], check=True)
        paths = list(Path(folder).iterdir())
        if {path.name for path in paths} != filenames(value):
            raise ValueError("Unexpected local distributions")
        return {p.name: contents(p.name, p.read_bytes(), value) for p in paths}


def prepare():
    current = tomllib.loads(PYPROJECT.read_text())["project"]["version"]
    latest, published, versions = published_package()
    candidate = build(latest)
    if candidate == published:
        print(f"Wheel and source unchanged from diffio {latest}")
        return latest, None
    release = (
        current
        if parse_version(current) > parse_version(latest)
        else bump_version(latest, "patch")
    )
    if release in versions:
        raise ValueError(f"diffio {release} already exists, check PyPI versions")
    stamp(release)
    print(f"Distributions changed since diffio {latest}, testing diffio {release}")
    return latest, release


if __name__ == "__main__":
    latest, release = prepare()
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"baseline={latest}", f"release={release or ''}", sep="\n", file=output)

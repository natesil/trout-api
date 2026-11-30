"""Read the public trout-data repo from GitHub without credentials.

- latest_commit() asks git's smart-HTTP endpoint for the branch head, the same
  request `git ls-remote` makes. It is not the REST API, so it does not use the
  60-requests-per-hour unauthenticated API quota.
- download_raw() streams the repo tarball for one commit and extracts only
  data/raw/YYYY-MM-DD/{streams,lakes,manifest}.json.
"""

from __future__ import annotations

import re
import shutil
import tarfile
import urllib.request
from pathlib import Path

USER_AGENT = "git/2.45.0 (trout-api)"
RAW_FILES = {"streams.json", "lakes.json", "manifest.json"}
DATE_DIR = re.compile(r"\d{4}-\d{2}-\d{2}")


def latest_commit(repo: str, branch: str, timeout: float = 30) -> str:
    url = f"https://github.com/{repo}.git/info/refs?service=git-upload-pack"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
    return parse_ref(body, f"refs/heads/{branch}")


def parse_ref(body: bytes, ref: str) -> str:
    """Find a ref's sha in a pkt-line ref advertisement."""
    target = ref.encode()
    pos = 0
    while pos + 4 <= len(body):
        length = int(body[pos : pos + 4], 16)
        if length == 0:  # flush packet
            pos += 4
            continue
        line = body[pos + 4 : pos + length].split(b"\0", 1)[0].rstrip(b"\n")
        pos += length
        sha, _, name = line.partition(b" ")
        if name == target and re.fullmatch(rb"[0-9a-f]{40}", sha):
            return sha.decode()
    raise LookupError(f"{ref} not found in ref advertisement")


def download_raw(repo: str, sha: str, dest: Path, timeout: float = 120) -> int:
    """Extract every raw snapshot file at `sha` into dest/YYYY-MM-DD/. Returns files written."""
    url = f"https://codeload.github.com/{repo}/tar.gz/{sha}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    written = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, tarfile.open(fileobj=resp, mode="r|gz") as tar:
        for member in tar:
            # <repo>-<sha>/data/raw/<date>/<file>; paths are rebuilt from checked parts,
            # never taken from the archive, so nothing can land outside dest.
            parts = member.name.split("/")
            if not (
                member.isfile()
                and len(parts) == 5
                and parts[1:3] == ["data", "raw"]
                and DATE_DIR.fullmatch(parts[3])
                and parts[4] in RAW_FILES
            ):
                continue
            target = dest / parts[3] / parts[4]
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tar.extractfile(member)
            assert src is not None
            with src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            written += 1
    if written == 0:
        raise RuntimeError(f"no raw snapshot files found in {repo}@{sha}")
    return written

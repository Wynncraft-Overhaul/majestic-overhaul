"""Zip every folder that a manifest includes (like config/), one zip per folder.

The installer downloads these zips from the "includes" release instead of
asking GitHub for every file in the folder, which GitHub rate-limits.

Usage: python3 scripts/zip_includes.py OUTPUT_DIR
A folder "a/b" becomes OUTPUT_DIR/a__b.zip; entries keep their repository
paths (config/foo.json), so the installer unpacks them into the modpack folder.
"""
from __future__ import annotations

import json
import os
import sys
import zipfile

MANIFESTS = ["universal.json", "universal-test.json"]


def included_folders() -> list[str]:
    folders = set()
    for manifest in MANIFESTS:
        if not os.path.exists(manifest):
            continue
        with open(manifest, encoding="utf-8") as f:
            for include in json.load(f).get("include", []):
                location = include["location"].strip("/")
                if os.path.isdir(location):
                    folders.add(location)
    return sorted(folders)


def zip_folder(folder: str, out_dir: str) -> str:
    path = os.path.join(out_dir, folder.replace("/", "__") + ".zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            for name in sorted(files):
                archive.write(os.path.join(root, name))
    return path


def main() -> None:
    out_dir = sys.argv[1]
    os.makedirs(out_dir, exist_ok=True)
    for folder in included_folders():
        path = zip_folder(folder, out_dir)
        print(f"{folder} -> {path} ({os.path.getsize(path)} bytes)")


if __name__ == "__main__":
    main()

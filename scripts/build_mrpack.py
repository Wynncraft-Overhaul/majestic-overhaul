"""Build Modrinth modpacks (.mrpack) from universal.json, one per preset.

Selection matches the installer: a preset's features, plus every
default-enabled item, plus "default", plus their "dependencies".

Mods, shaders and resource packs are added as downloads when they are hosted
somewhere Modrinth accepts (Modrinth, GitHub). Anything else (CurseForge,
Mediafire, ...) is left out and reported. GitHub "include" files (configs,
options.txt, bundled resource packs, shader settings) go into overrides/.
Remote includes (Dropbox data) are never included.

Usage: python3 scripts/build_mrpack.py [output_dir]
Writes <output_dir>/*.mrpack and <output_dir>/summary.md. Standard library only.
"""
import hashlib
import io
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://api.modrinth.com/v2"
USER_AGENT = "Wynncraft-Overhaul/majestic-overhaul (mrpack builder)"
# Hosts Modrinth accepts in modrinth.index.json download links
ALLOWED_HOSTS = {"cdn.modrinth.com", "github.com", "raw.githubusercontent.com", "gitlab.com"}
# Only useful with the installer (reads the installer's local manifest)
INSTALLER_ONLY = {"notifier"}
FOLDERS = {"mods": "mods", "shaderpacks": "shaderpacks", "resourcepacks": "resourcepacks"}


def fetch(url, binary=False):
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
                return data if binary else json.loads(data)
        except Exception as e:  # retry network hiccups / rate limits
            if attempt == 3:
                raise RuntimeError(f"{url}: {e}") from e
            time.sleep(5 * (attempt + 1))


def selected_ids(manifest, preset):
    """Feature ids the installer would enable for this preset."""
    ids = set(preset.get("enabled_features", [])) | {"default"}
    groups = ["mods", "shaderpacks", "resourcepacks", "include", "remote_include"]
    components = [c for g in groups for c in manifest.get(g, [])]
    ids |= {c["id"] for c in components if c.get("default_enabled") and c.get("id")}
    deps = {c.get("id"): c.get("dependencies") or [] for c in components}
    stack = list(ids)
    while stack:
        for dep in deps.get(stack.pop(), []):
            if dep not in ids:
                ids.add(dep)
                stack.append(dep)
    return ids


class Resolver:
    """Turns manifest items into modrinth.index.json file entries (cached)."""

    def __init__(self, loader):
        self.loader = loader
        self.cache = {}

    def resolve(self, item, folder):
        key = (item["source"], item["location"], item["version"])
        if key not in self.cache:
            self.cache[key] = self._resolve(item, folder)
        return self.cache[key]

    def _resolve(self, item, folder):
        """Return (entry, None) or (None, reason it was left out)."""
        if item["source"] == "modrinth":
            return self._from_modrinth_project(item, folder)
        host = urllib.parse.urlparse(item["location"]).hostname or ""
        if item["source"] != "ddl" or host not in ALLOWED_HOSTS:
            return None, f"hosted on {host or item['source']}"
        if host == "cdn.modrinth.com":
            return self._from_modrinth_cdn(item, folder)
        data = fetch(item["location"], binary=True)
        name = urllib.parse.unquote(item["location"].rsplit("/", 1)[-1])
        return entry(f"{folder}/{name}", item["location"], len(data),
                     hashlib.sha1(data).hexdigest(), hashlib.sha512(data).hexdigest()), None

    def _from_modrinth_project(self, item, folder):
        # Same version choice as the installer: exact version_number + loader
        versions = fetch(f"{API}/project/{item['location']}/version")
        for v in versions:
            if v["version_number"] == item["version"] and (
                "minecraft" in v["loaders"] or self.loader in v["loaders"] or folder == "shaderpacks"
            ):
                return file_entry(v["files"][0], folder), None
        return None, f"version {item['version']} not found on Modrinth"

    def _from_modrinth_cdn(self, item, folder):
        # https://cdn.modrinth.com/data/<project>/versions/<version>/<file>
        parts = urllib.parse.urlparse(item["location"]).path.split("/")
        version = fetch(f"{API}/version/{parts[4]}")
        name = urllib.parse.unquote(parts[-1])
        for f in version["files"]:
            if f["filename"] == name:
                return file_entry(f, folder), None
        return None, "file not found in its Modrinth version"


def entry(path, url, size, sha1, sha512):
    return {
        "path": path,
        "hashes": {"sha1": sha1, "sha512": sha512},
        "env": {"client": "required", "server": "unsupported"},
        "downloads": [url],
        "fileSize": size,
    }


def file_entry(f, folder):
    return entry(f"{folder}/{f['filename']}", f["url"], f["size"], f["hashes"]["sha1"], f["hashes"]["sha512"])


def add_overrides(zf, manifest, ids):
    """Copy selected GitHub include files/folders into overrides/."""
    added = []
    for inc in manifest.get("include", []):
        if inc.get("id") not in ids or inc.get("source", "github") != "github":
            continue
        rel = urllib.parse.unquote(inc["location"])
        src = os.path.join(ROOT, rel)
        if os.path.isdir(src):
            for dirpath, _, files in os.walk(src):
                for name in sorted(files):
                    full = os.path.join(dirpath, name)
                    zf.write(full, "overrides/" + os.path.relpath(full, ROOT).replace(os.sep, "/"))
        elif os.path.isfile(src):
            zf.write(src, "overrides/" + rel)
        else:
            print(f"warning: include '{rel}' not found in repo", file=sys.stderr)
            continue
        added.append(inc.get("name") or rel)
    return added


def build(manifest, preset, resolver, out_dir):
    ids = selected_ids(manifest, preset)
    files, skipped = [], []
    for group, folder in FOLDERS.items():
        for item in manifest.get(group, []):
            if item["id"] not in ids:
                continue
            if item["id"] in INSTALLER_ONLY:
                skipped.append((item["name"], "only works with the installer"))
                continue
            result, reason = resolver.resolve(item, folder)
            if result:
                files.append(result)
            else:
                skipped.append((item["name"], reason))

    index = {
        "formatVersion": 1,
        "game": "minecraft",
        "versionId": manifest["modpack_version"],
        "name": f"{manifest['name']} - {preset['name'].title()}",
        "summary": manifest.get("short_description") or manifest.get("description", ""),
        "files": files,
        "dependencies": {
            "minecraft": manifest["minecraft_version"],
            f"{manifest['loader']['type']}-loader": manifest["loader"]["version"],
        },
    }
    file_name = f"{manifest['name'].replace(' ', '-')}-{preset['id']}-{manifest['modpack_version']}.mrpack"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("modrinth.index.json", json.dumps(index, indent=2))
        overrides = add_overrides(zf, manifest, ids)
    with open(os.path.join(out_dir, file_name), "wb") as fh:
        fh.write(buf.getvalue())

    remote = [r.get("name") or r["id"] for r in manifest.get("remote_include", []) if r["id"] in ids]
    lines = [f"### {preset['name']} → `{file_name}`", "",
             f"- {len(files)} downloads, overrides: {', '.join(overrides) or 'none'}"]
    for name, reason in skipped:
        lines.append(f"- left out: **{name}** ({reason})")
    for name in remote:
        lines.append(f"- left out: **{name}** (remote download, not allowed in .mrpack)")
    return "\n".join(lines)


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "mrpack")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(ROOT, "universal.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    with open(os.path.join(ROOT, "presets.json"), encoding="utf-8") as fh:
        presets = json.load(fh)["presets"]
    resolver = Resolver(manifest["loader"]["type"])
    sections = []
    for preset in presets:
        # Skip presets with no features of their own (e.g. "custom")
        if not set(preset.get("enabled_features", [])) - {"default"}:
            continue
        print(f"Building {preset['id']}...")
        sections.append(build(manifest, preset, resolver, out_dir))
    summary = f"## Modrinth packs for {manifest['modpack_version']}\n\n" + "\n\n".join(sections) + "\n"
    with open(os.path.join(out_dir, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write(summary)
    print(summary)


if __name__ == "__main__":
    main()

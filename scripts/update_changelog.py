"""Add a changelog.json entry when universal.json's modpack_version changes.

Compares universal.json at the commit that introduced the previous version
with the current one and writes NEW / UPDATED / REMOVED lines, a line when
configs or other bundled files changed, and the titles of the commits in
between that touched pack files (bot and default "Update file.json" style
titles are skipped).

Usage: python3 scripts/update_changelog.py <previous_commit>
  <previous_commit>: commit before this push (github.event.before)
Exits without changes if the version did not change or already has an entry.
Needs full git history. Standard library only.
"""
import datetime
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GROUPS = ["mods", "shaderpacks", "resourcepacks", "include", "remote_include"]
# Commit titles that say nothing beyond the item diff
NOISE = re.compile(
    r"\[skip ci\]|^Merge |^Add files via upload|^Update [\w.-]+\.(json|md|txt|py|yml)$"
    r"|^(Update|Change|Bump) (the )?(modpack )?version",
    re.IGNORECASE,
)
# Files that are part of the pack besides universal.json itself
PACK_PATHS = ["config", "options.txt", "servers.dat", "resourcepacks", "shaderpacks"]


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def manifest_at(commit):
    try:
        return json.loads(git("show", f"{commit}:universal.json"))
    except (subprocess.CalledProcessError, json.JSONDecodeError):
        return None


def release_commit(before, version):
    """Earliest commit in the run of universal.json commits (ending at `before`)
    whose modpack_version is `version`: the commit that released it."""
    found = before
    for commit in git("log", "--format=%H", before, "--", "universal.json").split():
        m = manifest_at(commit)
        if not m or m.get("modpack_version") != version:
            break
        found = commit
    return found


def items(manifest):
    out = {}
    for group in GROUPS:
        for c in manifest.get(group, []):
            key = c.get("id") or c.get("location")
            out[key] = (c.get("name") or key, c.get("version"))
    return out


def importance(old, new):
    o = [int(x) for x in re.findall(r"\d+", old)[:3]] + [0, 0, 0]
    n = [int(x) for x in re.findall(r"\d+", new)[:3]] + [0, 0, 0]
    if n[0] != o[0]:
        return "major"
    if n[1] != o[1]:
        return "minor"
    return "bugfix"


def main():
    before = sys.argv[1]
    current = manifest_at("HEAD")
    previous = manifest_at(before)
    if not current or not previous:
        print("No previous universal.json to compare with.")
        return
    old_v, new_v = previous["modpack_version"], current["modpack_version"]
    if old_v == new_v:
        print(f"Version unchanged ({new_v}).")
        return

    path = os.path.join(ROOT, "changelog.json")
    with open(path, encoding="utf-8") as fh:
        changelog = json.load(fh)
    if any(e.get("version") == new_v for e in changelog["entries"]):
        print(f"Changelog already has {new_v}.")
        return

    base = release_commit(before, old_v)
    old, new = items(manifest_at(base)), items(current)
    added = sorted(new[k][0] for k in new.keys() - old.keys())
    removed = sorted(old[k][0] for k in old.keys() - new.keys())
    updated = sorted(new[k][0] for k in new.keys() & old.keys() if new[k][1] != old[k][1])

    lines = []
    if added:
        lines.append("NEW: " + ", ".join(added))
    if updated:
        lines.append("UPDATED: " + ", ".join(updated))
    if removed:
        lines.append("REMOVED: " + ", ".join(removed))
    if git("diff", "--name-only", base, "HEAD", "--", *PACK_PATHS).strip():
        lines.append("Updated configs and bundled files")
    titles = git("log", "--format=%s", "--no-merges", f"{base}..HEAD", "--",
                 "universal.json", "presets.json", *PACK_PATHS).splitlines()
    for title in dict.fromkeys(t.strip() for t in titles):  # keep order, drop duplicates
        if title and not NOISE.search(title):
            lines.append(title)

    level = importance(old_v, new_v)
    entry = {
        "title": "Major update" if level == "major" else "Minor update",
        "contents": f"<p>Modpack version {new_v}</p><ul>"
        + "".join(f"<li>{escape(l)}</li>" for l in (lines or ["Minor updates and fixes"]))
        + "</ul>",
        "date": datetime.date.today().strftime("%B %Y"),
        "version": new_v,
        "importance": level,
    }
    changelog["entries"].insert(0, entry)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(changelog, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(json.dumps(entry, indent=2))


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


if __name__ == "__main__":
    main()

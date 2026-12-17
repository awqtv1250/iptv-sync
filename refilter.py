#!/usr/bin/env python3
"""Re-check the suxuang upstream and regenerate the four split playlists.

Classification (same rule the user chose on 2026-12-17):
  ok       -> stream URL answers 200/206
  dead     -> stream URL answers 404/500 (confirmed gone, removed)
  other    -> timeout / 403 / anything else (kept; may be mainland-only)
filtered = ok + other. Upstream URL comes from env SUXUANG_URL (secret),
never hard-code it. Designed to run daily in GitHub Actions on the
iptv-sync repo and commit the four .m3u files only when they change.
"""
import concurrent.futures
import os
import sys
import urllib.request
import urllib.error

UA = {"User-Agent": "okhttp/4.9.3"}
TIMEOUT = 8
WORKERS = 32


def parse(text):
    entries, pending = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line == "#EXTM3U":
            continue
        if line.startswith("#"):
            pending.append(line)
        else:
            entries.append((pending, line))
            pending = []
    return entries


def check(url):
    req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-1023"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            r.read(1024)
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


def write(path, entries):
    with open(path, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for meta, url in entries:
            for m in meta:
                f.write(m + "\n")
            f.write(url + "\n")


def main():
    src = os.environ.get("SUXUANG_URL")
    if not src:
        sys.exit("SUXUANG_URL env not set")
    req = urllib.request.Request(src, headers=UA)
    text = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    entries = parse(text)
    if not entries:
        sys.exit("upstream returned no channels; keeping old files")
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
        codes = list(ex.map(lambda e: check(e[1]), entries))
    ok = [e for e, c in zip(entries, codes) if c in (200, 206)]
    dead = [e for e, c in zip(entries, codes) if c in (404, 500)]
    other = [e for e, c in zip(entries, codes) if c not in (200, 206, 404, 500)]
    # Safety: if almost everything suddenly fails, upstream/route is broken,
    # not the channels -- keep yesterday's files instead of wiping the list.
    if len(ok) < len(entries) * 0.1:
        sys.exit(f"only {len(ok)}/{len(entries)} ok; suspect upstream outage, aborting")
    write("suxuang-ok.m3u", ok)
    write("suxuang-dead.m3u", dead)
    write("suxuang-other.m3u", other)
    write("suxuang-filtered.m3u", ok + other)
    print(f"total={len(entries)} ok={len(ok)} dead={len(dead)} other={len(other)}")


if __name__ == "__main__":
    main()

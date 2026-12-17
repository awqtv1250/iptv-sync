#!/usr/bin/env python3
"""Daily re-check: suxuang + FreeTV, keep explicitly playable, merge.

suxuang: ok=200/206, dead=404/500, other=timeout/403/... (kept in filtered)
FreeTV : only ok channels are kept (user: 不能用的去掉)
merged = FreeTV ok first, then suxuang ok, deduped by stream URL.
Writes suxuang-ok/dead/other/filtered + suxuang-merged.m3u.
SUXUANG_URL from env; FREETV_URL env or public default.
"""
import concurrent.futures
import os
import re
import sys
import urllib.request
import urllib.error

UA = {"User-Agent": "okhttp/4.9.3"}
TIMEOUT = 8
WORKERS = 32
FREETV_DEFAULT = "http://freetv.us.ci/live.m3u"


def parse(text):
    entries, pending = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#EXTM3U"):
            continue
        if line.startswith("#http://") or line.startswith("#https://"):
            continue  # commented-out alternate URL, not playable
        if line.startswith("#"):
            if line.startswith("#EXTINF") and any(p.startswith("#EXTINF") for p in pending):
                pending = []  # previous channel had no URL -> drop
            pending.append(line)
        else:
            entries.append((pending, line))
            pending = []
    return entries


def check(url):
    """Return (code, final_url). 200 with an HTML error page body
    (403/expired pages) counts as 0, not playable. Short-link hosts
    (r.jdshipin.com) are resolved to their final URL because TV
    players fail on the multi-redirect chain (user report 2026-12-18)."""
    req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-1023"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            head = r.read(1024)
            if not head:
                return 0, url
            low = head.lstrip().lower()
            if low.startswith(b"<html") or low.startswith(b"<!doctype"):
                return 0, url
            final = r.geturl()
            if "r.jdshipin.com" in url and final != url:
                return r.status, final
            return r.status, url
    except urllib.error.HTTPError as e:
        return e.code, url
    except Exception:
        return 0, url


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")


def write(path, entries, header="#EXTM3U"):
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n")
        for meta, url in entries:
            for m in meta:
                if m.startswith("#EXTINF") or m.startswith("#EXTVLCOPT") or m.startswith("#KODIPROP"):
                    f.write(m + "\n")
            f.write(url + "\n")


GROUP_ORDER = ["4K频道", "央视卫视", "港澳台频道", "地方频道", "国际频道",
               "电视剧频道", "点播电影", "春晚频道", "动画频道", "数字频道"]


def normalize_sort(entries):
    """港澳台/港澳台频道/港澳代理并成一个分组，全表按分组+频道名排序（用户 2026-12-18）。"""
    out = []
    for meta, url in entries:
        meta = [re.sub(r'group-title="(港澳台|港澳台频道|港澳代理)"',
                       'group-title="港澳台频道"', m) for m in meta]
        meta = [re.sub(r'group-title="(卫视频道|APTV专享|央视频道)"',
                       'group-title="央视卫视"', m) for m in meta]
        meta = [re.sub(r'group-title="(新闻|纪录片)"',
                       'group-title="数字频道"', m) for m in meta]
        meta = [re.sub(r'group-title="(虎牙影视|斗鱼影视)"',
                       'group-title="点播电影"', m) for m in meta]
        meta = [re.sub(r'group-title="☘️[^"]*频道"',
                       'group-title="地方频道"', m) for m in meta]
        meta = [re.sub(r'group-title="电影"',
                       'group-title="港澳台频道"', m) for m in meta]
        meta = [re.sub(r'group-title="埋堆堆频道"',
                       'group-title="电视剧频道"', m) for m in meta]
        out.append((meta, url))
    def key(e):
        meta = e[0]
        m = re.search(r'group-title="([^"]*)"', meta[-1]) if meta else None
        g = m.group(1) if m else ""
        name = meta[-1].rsplit(",", 1)[-1].strip() if meta else ""
        rank = GROUP_ORDER.index(g) if g in GROUP_ORDER else 100
        return (rank, g, name)
    return sorted(out, key=key)


def main():
    src = os.environ.get("SUXUANG_URL")
    if not src:
        sys.exit("SUXUANG_URL env not set")
    entries = parse(fetch(src))
    if not entries:
        sys.exit("suxuang upstream returned no channels; keeping old files")
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
        results = list(ex.map(lambda e: check(e[1]), entries))
    codes = [c for c, _ in results]
    # 龙华 cdn8 海外返回过期页但国内可播（用户 2026-12-18 确认），白名单保留
    for i, (meta, url) in enumerate(entries):
        if "cdn8.163189.xyz" in url and any("龙华" in m for m in meta):
            codes[i] = 200
    entries = [(meta, final) for (meta, _), (_, final) in zip(entries, results)]
    ok = [e for e, c in zip(entries, codes) if c in (200, 206)]
    # 港澳代理组凤凰三条一帧一帧，用户 2026-12-18 要求删除（其他组已有凤凰）
    ok = [e for e in ok if not (any('group-title="港澳代理"' in m for m in e[0]) and any("凤凰" in m for m in e[0]))]
    # 咪咕央视组用户 2026-12-18 要求去掉
    ok = [e for e in ok if not any('group-title="咪咕央视"' in m for m in e[0])]
    dead = [e for e, c in zip(entries, codes) if c in (404, 500)]
    other = [e for e, c in zip(entries, codes) if c not in (200, 206, 404, 500)]
    if len(ok) < len(entries) * 0.1:
        sys.exit(f"only {len(ok)}/{len(entries)} ok; suspect upstream outage, aborting")
    write("suxuang-ok.m3u", normalize_sort(ok))
    write("suxuang-dead.m3u", dead)
    write("suxuang-other.m3u", other)
    write("suxuang-filtered.m3u", ok + other)

    free_ok = []
    try:
        free_entries = parse(fetch(os.environ.get("FREETV_URL", FREETV_DEFAULT)))
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
            fresults = list(ex.map(lambda e: check(e[1]), free_entries))
        fcodes = [c for c, _ in fresults]
        free_entries = [(m, f) for (m, _), (_, f) in zip(free_entries, fresults)]
        # one retry for failures before dropping
        idx = [i for i, c in enumerate(fcodes) if c not in (200, 206)]
        if idx:
            with concurrent.futures.ThreadPoolExecutor(16) as ex:
                retry = list(ex.map(lambda i: check(free_entries[i][1]), idx))
            for i, (c, final) in zip(idx, retry):
                if c in (200, 206):
                    fcodes[i] = c
                    free_entries[i] = (free_entries[i][0], final)
        free_ok = [e for e, c in zip(free_entries, fcodes) if c in (200, 206)]
        if len(free_ok) < len(free_entries) * 0.3:
            print(f"freetv only {len(free_ok)}/{len(free_entries)} ok; skipping freetv in merge")
            free_ok = []
    except Exception as e:
        print(f"freetv fetch/check failed ({e}); merging suxuang only")

    seen, merged = set(), []
    for e in free_ok + ok:  # FreeTV first (user 2026-12-18)
        if e[1] in seen:
            continue
        seen.add(e[1])
        merged.append(e)
    write("suxuang-merged.m3u", normalize_sort(merged),
          '#EXTM3U x-tvg-url="https://epg.112114.xyz/pp.xml"')
    print(f"suxuang total={len(entries)} ok={len(ok)} dead={len(dead)} other={len(other)} "
          f"freetv_ok={len(free_ok)} merged={len(merged)}")


if __name__ == "__main__":
    main()

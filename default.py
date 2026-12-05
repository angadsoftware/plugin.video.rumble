# -*- coding: utf-8 -*-
# Rumble addon for Kodi
# Copyright (C) ANGAD Software
# SPDX-License-Identifier: GPL-3.0-or-later

import gzip
import html
import http.cookiejar
import json
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, quote_plus, urlencode, urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
ADDON_PATH = ADDON.getAddonInfo("path")
HANDLE = int(sys.argv[1])
PLUGIN_URL = sys.argv[0]
SITE = "https://rumble.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
QUALITY_MAP = {0: 0, 1: 1080, 2: 720, 3: 480, 4: 360}  # 5 = ask

CATEGORIES = [
    ("News", "news"), ("Viral", "viral"), ("Podcasts", "podcasts"),
    ("Entertainment", "entertainment"), ("Sports", "sports"),
    ("Science", "science"), ("Technology", "technology"),
    ("Gaming", "gaming"), ("Vlogs", "vlogs"), ("Finance", "finance"),
    ("Music", "music"), ("Cooking", "cooking"),
]


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def S(string_id):
    return ADDON.getLocalizedString(string_id)


def log(msg):
    xbmc.log("[%s] %s" % (ADDON_ID, msg), xbmc.LOGINFO)


def notify(msg, level=xbmcgui.NOTIFICATION_ERROR):
    xbmcgui.Dialog().notification("Rumble", msg, level, 4000)


def build_url(**kwargs):
    return PLUGIN_URL + "?" + urlencode({k: v for k, v in kwargs.items() if v is not None})


_COOKIES = http.cookiejar.CookieJar()
_OPENER = build_opener(HTTPCookieProcessor(_COOKIES))
LAST_ERROR = {"msg": ""}


def http_get(url, accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
             referer=None):
    log("GET " + url)
    headers = {
        "User-Agent": UA,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip",
        "Referer": referer or (SITE + "/"),
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
    }
    try:
        with _OPENER.open(Request(url, headers=headers), timeout=20) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", "replace")
    except HTTPError as exc:
        LAST_ERROR["msg"] = "HTTP %s" % exc.code
        log("HTTP error %s for %s" % (exc.code, url))
    except (URLError, OSError, EOFError) as exc:
        LAST_ERROR["msg"] = str(getattr(exc, "reason", exc))[:60]
        log("Network error for %s: %s" % (url, exc))
    return None


def clean(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def parse_duration(text):
    try:
        secs = 0
        for part in (text or "").strip().split(":"):
            secs = secs * 60 + int(part)
        return secs
    except ValueError:
        return 0


def with_page(url, page):
    if page <= 1:
        return url
    return url + ("&" if "?" in url else "?") + "page=%d" % page


# --------------------------------------------------------------------------
# scraping
# --------------------------------------------------------------------------
ANCHOR_RE = re.compile(r"<a\b[^>]*>", re.I)
HREF_RE = re.compile(r'href="([^"]+)"', re.I)
VIDEO_HREF_RE = re.compile(r"^/(v[a-z0-9]+)-[^\"]*\.html", re.I)


def parse_cards(page_html):
    """Extract video cards from any Rumble listing page."""
    starts = []
    for m in ANCHOR_RE.finditer(page_html):
        tag = m.group(0)
        if "video-item--a" in tag:
            h = HREF_RE.search(tag)
            if h:
                href = html.unescape(h.group(1))
                if VIDEO_HREF_RE.match(href):
                    starts.append((m.start(), href))
    videos, seen = [], set()
    for i, (pos, href) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(page_html)
        block = page_html[pos:end]
        if href in seen:
            continue
        seen.add(href)

        title = ""
        m = re.search(r'video-item--title[^>]*>(.*?)</', block, re.S)
        if m:
            title = clean(m.group(1))
        if not title:
            m = re.search(r'<img[^>]*alt="([^"]*)"', block)
            title = clean(m.group(1)) if m else href

        thumb = ""
        m = re.search(r'<img[^>]*?(?:data-src|src)="([^"]+)"', block)
        if m:
            thumb = urljoin(SITE, html.unescape(m.group(1)))

        m = re.search(r'video-item--duration[^>]*data-value="([^"]+)"', block)
        duration = parse_duration(m.group(1)) if m else 0

        views = ""
        m = re.search(r'video-item--views[^>]*data-value="([^"]+)"', block)
        if m:
            views = html.unescape(m.group(1))

        published = ""
        m = re.search(r'<time[^>]*datetime="([^"]+)"', block)
        if m:
            published = m.group(1)[:10]

        channel_name, channel_path = "", ""
        m = re.search(r'<a[^>]*rel="author"[^>]*>', block)
        if not m:
            m = re.search(r'<a[^>]*video-item--by-a[^>]*>', block)
        if m:
            h = HREF_RE.search(m.group(0))
            if h:
                channel_path = html.unescape(h.group(1))
        m = re.search(r'video-item--by-name[^>]*>(.*?)</', block, re.S)
        if m:
            channel_name = clean(m.group(1))

        videos.append({
            "id": VIDEO_HREF_RE.match(href).group(1),
            "href": href, "title": title, "thumb": thumb,
            "duration": duration, "views": views, "published": published,
            "channel": channel_name, "channel_path": channel_path,
            "live": "video-item--live" in block or "is-live" in block,
        })
    return videos


def get_streams(video_id):
    """Return (mp4/webm list [(height, url)], hls_url, title, thumb)."""
    url = "%s/embedJS/u3/?request=video&ver=2&v=%s" % (SITE, video_id)
    raw = http_get(url, "application/json")
    data = None
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    if not data or not isinstance(data, dict):
        return [], None, "", ""

    files, hls = [], None
    ua = data.get("ua") or data.get("u") or {}
    for fmt in ("mp4", "webm"):
        group = ua.get(fmt)
        if isinstance(group, dict):
            if "url" in group:  # legacy flat shape
                files.append((0, group["url"]))
                continue
            for key, val in group.items():
                if not isinstance(val, dict) or not val.get("url"):
                    continue
                meta = val.get("meta") or {}
                try:
                    height = int(meta.get("h") or key)
                except (TypeError, ValueError):
                    height = 0
                files.append((height, val["url"]))
    h = ua.get("hls")
    if isinstance(h, dict):
        if "url" in h:
            hls = h["url"]
        else:
            for val in h.values():
                if isinstance(val, dict) and val.get("url"):
                    hls = val["url"]
                    break
    return files, hls, data.get("title", ""), data.get("i", "")


# --------------------------------------------------------------------------
# views
# --------------------------------------------------------------------------
def add_dir(label, url):
    item = xbmcgui.ListItem(label=label)
    item.setArt({"icon": ADDON_PATH + "/icon.png", "fanart": ADDON_PATH + "/fanart.jpg"})
    xbmcplugin.addDirectoryItem(HANDLE, url, item, True)


def root():
    entries = [
        (30000, build_url(action="list", path="/videos?sort=views&date=today")),
        (30001, build_url(action="list", path="/videos?sort=views&date=this-week")),
        (30002, build_url(action="list", path="/videos?sort=date")),
        (30003, build_url(action="list", path="/editor-picks")),
        (30004, build_url(action="list", path="/live")),
        (30005, build_url(action="categories")),
        (30006, build_url(action="search")),
    ]
    for sid, url in entries:
        add_dir(S(sid), url)
    xbmcplugin.endOfDirectory(HANDLE)


def categories():
    for label, slug in CATEGORIES:
        add_dir(label, build_url(action="list", path="/category/%s" % slug))
    xbmcplugin.endOfDirectory(HANDLE)


def set_info(item, v):
    plot_parts = [p for p in (v["channel"], "%s views" % v["views"] if v["views"] else "",
                              "LIVE" if v["live"] else "") if p]
    plot = "\n".join(plot_parts)
    tag = item.getVideoInfoTag()
    if hasattr(tag, "setTitle"):  # Kodi 20+
        tag.setTitle(v["title"])
        tag.setPlot(plot)
        tag.setDuration(v["duration"])
        if v["published"]:
            tag.setPremiered(v["published"])
        tag.setMediaType("video")
    else:  # Kodi 19
        info = {"title": v["title"], "plot": plot, "duration": v["duration"],
                "mediatype": "video"}
        if v["published"]:
            info["premiered"] = v["published"]
        item.setInfo("video", info)


def list_videos(path, page):
    page_html = http_get(with_page(SITE + path, page))
    if page_html is None:
        notify("%s (%s)" % (S(30011), LAST_ERROR["msg"] or "?"))
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    render(parse_cards(page_html), {"action": "list", "path": path}, page)


def render(videos, next_args, page):
    xbmcplugin.setContent(HANDLE, "videos")
    if not videos:
        notify(S(30012), xbmcgui.NOTIFICATION_INFO)
    for v in videos:
        label = ("[LIVE] " if v["live"] else "") + v["title"]
        item = xbmcgui.ListItem(label=label)
        set_info(item, v)
        item.setArt({"thumb": v["thumb"], "icon": v["thumb"],
                     "poster": v["thumb"], "fanart": v["thumb"]})
        item.setProperty("IsPlayable", "true")
        if v["channel_path"]:
            chan_url = build_url(action="list", path=v["channel_path"])
            item.addContextMenuItems([(S(30008), "Container.Update(%s)" % chan_url)])
        xbmcplugin.addDirectoryItem(
            HANDLE, build_url(action="play", id=v["id"], href=v["href"]), item, False)
    if len(videos) >= 10:
        args = dict(next_args)
        args["page"] = page + 1
        add_dir("%s >>" % S(30007), build_url(**args))
    xbmcplugin.endOfDirectory(HANDLE)


def search(query, page):
    if not query:
        kb = xbmc.Keyboard("", S(30013))
        kb.doModal()
        if not kb.isConfirmed() or not kb.getText().strip():
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
            return
        query = kb.getText().strip()
    q = quote_plus(query)
    candidates = [
        "%s/search/video?q=%s" % (SITE, q),
        "%s/search/all?q=%s" % (SITE, q),
        "%s/search/video?q=%s&sort=views" % (SITE, q),
        "%s/search?q=%s" % (SITE, q),
    ]
    page_html = None
    for cand in candidates:
        page_html = http_get(with_page(cand, page), referer=SITE + "/")
        if page_html is not None and parse_cards(page_html):
            break
    if page_html is None:
        notify("%s (%s)" % (S(30011), LAST_ERROR["msg"] or "?"))
        xbmcplugin.endOfDirectory(HANDLE, succeeded=False)
        return
    render(parse_cards(page_html), {"action": "search", "q": query}, page)


def play(video_id, href):
    files, hls, title, thumb = get_streams(video_id)
    if not files and not hls:
        # The id in the page URL can differ from the embed id: read it from the page.
        page_html = http_get(SITE + href) if href else None
        if page_html:
            m = re.search(r'rumble\.com/embed/(v[a-z0-9]+)', page_html)
            if m and m.group(1) != video_id:
                files, hls, title, thumb = get_streams(m.group(1))

    chosen = None
    try:
        q = int(ADDON.getSetting("quality") or 0)
    except ValueError:
        q = 0
    prefer_hls = ADDON.getSetting("prefer_hls") == "true"

    if files and not (prefer_hls and hls):
        files = sorted(set(files), key=lambda f: f[0], reverse=True)
        if q == 5 and len(files) > 1:
            idx = xbmcgui.Dialog().select(
                S(30009), [("%sp" % f[0]) if f[0] else "?" for f in files])
            if idx < 0:
                xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
                return
            chosen = files[idx][1]
        else:
            limit = QUALITY_MAP.get(q, 0)
            if limit:
                fitting = [f for f in files if 0 < f[0] <= limit]
                chosen = (fitting[0] if fitting else files[-1])[1]
            else:
                chosen = files[0][1]
    elif hls:
        chosen = hls

    if not chosen:
        notify(S(30010))
        xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        return

    item = xbmcgui.ListItem(path=chosen)
    if title:
        item.setInfo("video", {"title": html.unescape(title)})
    if thumb:
        item.setArt({"thumb": thumb})
    if chosen.endswith(".m3u8") or "m3u8" in chosen:
        item.setMimeType("application/x-mpegURL")
    xbmcplugin.setResolvedUrl(HANDLE, True, item)


# --------------------------------------------------------------------------
# router
# --------------------------------------------------------------------------
def router(params):
    action = params.get("action")
    page = int(params.get("page", 1))
    if action is None:
        root()
    elif action == "list":
        list_videos(params["path"], page)
    elif action == "categories":
        categories()
    elif action == "search":
        search(params.get("q"), page)
    elif action == "play":
        play(params["id"], params.get("href"))


if __name__ == "__main__":
    router(dict(parse_qsl(sys.argv[2][1:])))

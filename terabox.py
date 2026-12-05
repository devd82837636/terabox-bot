import os
import re
import asyncio
from urllib.parse import parse_qs, quote, urlparse

import httpx

import config


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)

WDZONE = "https://wdzone-terabox-api.vercel.app/api?url={url}"

TERABOX_HOSTS = (
    "terabox.com", "terabox.app", "terabox.club", "terabox.fun",
    "terabox.link", "terabox.tech", "terabox1.com",
    "1024tera.com", "1024terabox.com", "tera1024box.com",
    "terasharelink.com", "terafileshare.com", "teraboxshare.com",
    "teraboxsharefile.com", "teraboxlink.com", "teraboxurl.com",
    "teraboxfile.com", "4funbox.com", "4funbox.co",
    "nephobox.com", "mirrobox.com", "momerybox.com",
    "tibibox.com", "gibibox.com", "pebibox.com",
    "dubox.com", "teraboxlite.com",
)

BRAND_HINTS = (
    "tera", "4funbox", "mirrobox", "nephobox", "momerybox", "tibibox",
    "dubox", "gibibox", "goaibox", "joybox", "pebibox", "fancybox",
    "bestclouddrive",
)

SHARE_PATHS = ("/s/", "/sharing/", "/share/link", "/web/share/", "/wap/share/")

URL_RE = re.compile(
    r"(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}"
    r"(?::\d+)?/[^\s<>\"']*",
    re.IGNORECASE,
)


def _second_level_domain(host):
    parts = host.split(".")
    return parts[-2] if len(parts) >= 2 else host


def _known_host(host):
    return any(
        host == allowed or host.endswith("." + allowed)
        for allowed in TERABOX_HOSTS
    )


def _looks_like_terabox(host, parsed):
    path = parsed.path.lower()
    query = parsed.query.lower()
    share_path = path.startswith(SHARE_PATHS) or "surl=" in query
    if _known_host(host):
        return True
    return share_path and any(h in _second_level_domain(host) for h in BRAND_HINTS)


def _normalize_url(url):
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        query = parse_qs(parsed.query)
        surl = (query.get("surl") or [""])[0].strip()
        if not surl or parsed.path.startswith("/s/"):
            return url
        share_id = surl if surl.startswith("1") else f"1{surl}"
        normalized = f"https://{host}/s/{share_id}"
        directory = (query.get("dir") or [""])[0]
        if directory:
            normalized += "?dir=" + quote(directory)
        return normalized
    except Exception:
        return url


def find_link(text):
    for match in URL_RE.finditer(text or ""):
        url = match.group(0).rstrip(").,;:!]>")
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        try:
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower()
            if host and _looks_like_terabox(host, parsed):
                return _normalize_url(url)
        except Exception:
            continue
    return None


def _surl(url):
    if not url:
        return None
    try:
        parsed = urlparse(url)
        surl = (parse_qs(parsed.query).get("surl") or [""])[0]
        if surl:
            return surl[1:] if surl.startswith("1") else surl
    except Exception:
        pass
    match = re.search(r"/s/1([\w-]+)", url, re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.search(r"/s/([\w-]+)", url, re.IGNORECASE)
    if match:
        v = match.group(1)
        return v[1:] if v.startswith("1") else v
    return None


def cache_key(url):
    """Stable cache key: share id + optional dir."""
    surl = _surl(url)
    if not surl:
        return url
    try:
        d = (parse_qs(urlparse(url).query).get("dir") or [""])[0]
        return f"{surl}::{d}" if d else surl
    except Exception:
        return surl


def _size_to_bytes(value):
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        return int(float(text))
    except Exception:
        pass
    match = re.match(r"^([\d.]+)\s*(B|KB|KIB|MB|MIB|GB|GIB|TB|TIB)$", text, re.IGNORECASE)
    if not match:
        return 0
    number = float(match.group(1))
    unit = match.group(2).upper()
    mult = {
        "B": 1, "KB": 1024, "KIB": 1024, "MB": 1024 ** 2,
        "MIB": 1024 ** 2, "GB": 1024 ** 3, "GIB": 1024 ** 3,
        "TB": 1024 ** 4, "TIB": 1024 ** 4,
    }
    return int(number * mult.get(unit, 1))


# ============ wdzone parser ============
def _parse_wdzone(j):
    if not isinstance(j, dict):
        return []
    info = next((j[k] for k in j if "extracted" in str(k).lower()), None)
    if info is None:
        info = j
    if isinstance(info, dict):
        info = [info]
    out = []
    for f in info or []:
        if not isinstance(f, dict):
            continue
        low = {str(k).lower().strip(): v for k, v in f.items()}

        def pick(*words):
            for w in words:
                if w in low and low[w]:
                    return low[w]
            for w in words:
                for k, v in low.items():
                    if w in k and v:
                        return v
            return None

        url = pick(
            "direct download link", "direct_download_link",
            "dlink", "download_url", "download_link", "download",
        )
        if not (isinstance(url, str) and url.startswith("http")):
            continue
        out.append({
            "name": str(pick("title", "file_name", "filename", "name") or "terabox_file"),
            "size": _size_to_bytes(pick("sizebytes", "size_bytes", "size") or 0),
            "download_url": url,
        })
    return out


# ============ cookie helper ============
def _clean_cookie(cookie):
    c = (cookie or "").strip().strip('"').strip("'").strip()
    if not c:
        return ""
    if "ndus" not in c.lower():
        c = "ndus=" + c.lstrip("=")
    if "lang=" not in c.lower():
        c = "lang=en; " + c
    return c.rstrip(";") + ";"


# ============ TeraboxDL (cookie extractor) ============
def _tdl_sync(link, cookie):
    from TeraboxDL import TeraboxDL
    return TeraboxDL(cookie).get_file_info(link)


async def _teraboxdl(link, cookie):
    if not cookie:
        return [], "TERABOX_COOKIE khali hai"
    print(f"🔎 TeraboxDL try: {link} | cookie length: {len(cookie)}", flush=True)
    try:
        info = await asyncio.to_thread(_tdl_sync, link, cookie)
    except ImportError:
        return [], "terabox-downloader install nahi hai"
    except Exception as e:
        import traceback
        print(f"❌ TeraboxDL EXCEPTION:\n{traceback.format_exc()}", flush=True)
        return [], f"error: {str(e)[:80]}"
    # DEBUG: library ne asli me kya diya (cookie isme nahi hota)
    print(f"🔎 TeraboxDL raw result: {repr(info)[:1200]}", flush=True)

    items = info if isinstance(info, list) else [info]
    out = []
    err = ""
    for it in items:
        if not isinstance(it, dict):
            continue
        if it.get("error"):
            err = err or str(it["error"])[:80]
            continue
        url = it.get("download_link")
        if isinstance(url, str) and url.startswith("http"):
            out.append({
                "name": str(it.get("file_name") or "terabox_file"),
                "size": int(it.get("sizebytes") or 0) or _size_to_bytes(it.get("file_size")),
                "download_url": url,
            })
    return (out, "") if out else ([], err or "download_link nahi mila")


async def _share_download(client, host, surl, data, items, cookie):
    """shorturlinfo se mile sign/shareid/uk ke saath asli dlink maangta hai."""
    sign, ts = data.get("sign"), data.get("timestamp")
    shareid, uk = data.get("shareid"), data.get("uk")
    missing = [n for n, v in (("sign", sign), ("ts", ts), ("shareid", shareid), ("uk", uk)) if not v]
    print(f"🔎 share fields missing: {missing or 'none'}", flush=True)
    if missing:
        return [], f"{host} fields kam: {','.join(missing)}"
    headers = {"User-Agent": UA, "Cookie": cookie, "Referer": f"https://{host}/"}
    js = ""
    try:
        pr = await client.get(f"https://{host}/s/1{surl}", headers=headers)
        m = re.search(r"fn%28%22([0-9A-Fa-f]+)%22%29", pr.text) or re.search(
            r"jsToken[\"']?\s*[:=]\s*[\"']([0-9A-Fa-f]+)[\"']", pr.text
        )
        js = m.group(1) if m else ""
        print(f"🔎 jsToken {'mila' if js else 'NAHI mila'}", flush=True)
    except Exception as e:
        print(f"❌ jsToken page error: {e}", flush=True)
    out = []
    why = ""
    for f in items:
        params = {
            "app_id": "250528", "channel": "dubox", "clienttype": "0", "web": "1",
            "sign": sign, "timestamp": ts, "shareid": shareid, "uk": uk,
            "product": "share", "nozip": "0", "fid_list": f"[{f.get('fs_id')}]",
        }
        if js:
            params["jsToken"] = js
        try:
            r = await client.get(f"https://{host}/share/download", params=params, headers=headers)
            print(f"🔎 share/download {host} HTTP {r.status_code}: {r.text[:500]}", flush=True)
            j = r.json()
        except Exception as e:
            print(f"❌ share/download error: {e}", flush=True)
            why = f"{host} share/download error {str(e)[:40]}"
            continue
        lst = j.get("list")
        dl = j.get("dlink") or ((lst[0].get("dlink") or None) if isinstance(lst, list) and lst and isinstance(lst[0], dict) else None)
        if isinstance(dl, str) and dl.startswith("http"):
            out.append({
                "name": str(f.get("server_filename") or "terabox_file"),
                "size": _size_to_bytes(f.get("size") or 0),
                "download_url": dl,
            })
        else:
            why = f"{host} share/download errno {j.get('errno')} {str(j.get('errmsg') or j.get('show_msg') or '')[:40]} jsToken={'yes' if js else 'no'}"
    return out, why


# ============ Direct TeraBox shorturlinfo (diagnostic + extractor) ============
async def _direct_terabox(client, surl, cookie):
    if not cookie:
        return [], "TERABOX_COOKIE khali hai"
    reasons = []
    for host in ("www.terabox.com", "www.1024tera.com"):
        try:
            r = await client.get(
                f"https://{host}/api/shorturlinfo",
                params={
                    "shorturl": f"1{surl}", "root": "1", "web": "1",
                    "app_id": "250528", "channel": "dubox", "clienttype": "0",
                },
                headers={"User-Agent": UA, "Cookie": cookie,
                         "Referer": f"https://{host}/"},
            )
            print(f"🔎 shorturlinfo {host} HTTP {r.status_code}: {r.text[:600]}", flush=True)
            data = r.json()
        except Exception as e:
            reasons.append(f"{host} error: {str(e)[:50]}")
            print(f"❌ shorturlinfo {host}: {e}", flush=True)
            continue
        if data.get("errno") not in (0, None):
            reasons.append(f"{host} info errno {data.get('errno')} {str(data.get('errmsg', ''))[:30]}")
            continue
        items = [f for f in (data.get("list") or []) if f.get("isdir") in (0, "0", None)]
        out = []
        for f in items:
            dlink = f.get("dlink")
            if isinstance(dlink, str) and dlink.startswith("http"):
                out.append({
                    "name": str(f.get("server_filename") or "terabox_file"),
                    "size": _size_to_bytes(f.get("size") or 0),
                    "download_url": dlink,
                })
        why = ""
        if not out and items:
            out, why = await _share_download(client, host, surl, data, items, cookie)
        if out:
            return out, ""
        reasons.append(why or f"{host}: {len(items)} file(s), dlink nahi")
    return [], " ; ".join(reasons)


# ============ wdzone API ============
async def _wdzone(client, link):
    api = WDZONE.format(url=link)
    tries = [("direct", api)]
    if config.DOWNLOAD_PROXY:
        tries.append(
            ("proxy", config.DOWNLOAD_PROXY.rstrip("/") + "/?url=" + quote(api, safe=""))
        )
    reasons = []
    for label, a in tries:
        try:
            r = await client.get(a, headers={"User-Agent": UA})
            print(f"wdzone {label} {r.status_code}: {r.text[:150]}", flush=True)
            try:
                files = _parse_wdzone(r.json())
            except Exception:
                reasons.append(f"{label} HTTP {r.status_code}, JSON nahi")
                continue
            if files:
                return files, ""
            reasons.append(f"{label} HTTP {r.status_code}, files khali")
        except Exception as e:
            print(f"wdzone {label} error: {e}", flush=True)
            reasons.append(f"{label} error: {str(e)[:60]}")
    return [], "; ".join(reasons)


# ============ main extractor ============
async def get_files(url, cookie=""):
    normalized = find_link(url) or _normalize_url(url)
    if not normalized:
        raise Exception("Valid TeraBox link nahi mila.")

    timeout = httpx.Timeout(connect=30.0, read=45.0, write=30.0, pool=30.0)
    surl = _surl(normalized)

    cands = []
    if surl:
        cands += [
            f"https://terasharelink.com/s/1{surl}",
            f"https://www.1024tera.com/s/1{surl}",
        ]
    if normalized not in cands:
        cands.append(normalized)

    problems = []

    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
        # 1. TeraboxDL (needs cookie)
        ck = _clean_cookie(cookie)
        tdl_links = []
        if surl:
            tdl_links = [
                f"https://www.terabox.app/s/1{surl}",
                f"https://www.1024terabox.com/s/1{surl}",
            ]
        tdl_reason = "link se ID nahi mili"
        for link in tdl_links:
            files, reason = await _teraboxdl(link, ck)
            if files:
                print(f"✅ TeraboxDL resolved {len(files)} file(s)", flush=True)
                return files
            tdl_reason = reason
            print(f"TeraboxDL fail: {reason}", flush=True)
        problems.append("cookie-api: " + tdl_reason)

        # 1b. Direct shorturlinfo
        d_files, d_reason = await _direct_terabox(client, surl, ck)
        if d_files:
            print(f"✅ Direct API resolved {len(d_files)} file(s)", flush=True)
            return d_files
        problems.append("direct: " + d_reason)

        # 2. wdzone (public API, direct + proxy)
        wd_reasons = []
        for link in cands:
            files, reason = await _wdzone(client, link)
            if files:
                print(f"✅ wdzone resolved {len(files)} file(s)", flush=True)
                return files
            wd_reasons.append(reason)
        problems.append("wdzone: " + (wd_reasons[0] if wd_reasons else "fail"))

    raise Exception(
        "Link resolve nahi hua (share private/expired ho sakta hai). "
        + " | ".join(problems)
    )


# ============ downloader ============
async def download(url, cookie="", path="file", progress=None, proxy=""):
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise Exception("Download URL invalid ya khali hai.")

    proxy = str(proxy or "").strip().rstrip("/")
    cookie = _clean_cookie(cookie)

    targets = []
    if cookie:
        targets.append(("direct+cookie", url, True))
    targets.append(("direct", url, False))
    if proxy:
        proxied = f"{proxy}/?url={quote(url, safe='')}"
        if cookie:
            targets.append(("proxy+cookie", proxied, True))
        targets.append(("proxy", proxied, False))

    temp_path = path + ".part"
    errors = []

    def _cleanup():
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass

    for label, fetch_url, send_cookie in targets:
        _cleanup()
        headers = {
            "User-Agent": UA,
            "Accept": "*/*",
            "Connection": "keep-alive",
            "Referer": "https://www.terabox.com/",
        }
        if send_cookie and cookie:
            headers["Cookie"] = cookie

        timeout = httpx.Timeout(connect=30.0, read=None, write=30.0, pool=30.0)

        try:
            async with httpx.AsyncClient(
                follow_redirects=True, timeout=timeout, headers=headers
            ) as client:
                async with client.stream("GET", fetch_url) as response:
                    ctype = response.headers.get("content-type", "").lower()

                    if (
                        response.status_code >= 400
                        or "html" in ctype
                        or "json" in ctype
                        or ctype.startswith("text/")
                    ):
                        body = b""
                        async for chunk in response.aiter_bytes(1024):
                            body = chunk
                            break
                        snippet = body.decode("utf-8", "ignore")[:120].replace("\n", " ")
                        print(f"❌ {label}: HTTP {response.status_code} {ctype} :: {snippet}", flush=True)
                        raise Exception(
                            f"HTTP {response.status_code} {ctype.split(';')[0]} {snippet[:60]}".strip()
                        )

                    total = int(response.headers.get("content-length", "0") or 0)
                    downloaded = 0

                    with open(temp_path, "wb") as fp:
                        async for chunk in response.aiter_bytes(chunk_size=512 * 1024):
                            if not chunk:
                                continue
                            fp.write(chunk)
                            downloaded += len(chunk)
                            if progress:
                                await progress(downloaded, total)

            size = os.path.getsize(temp_path) if os.path.exists(temp_path) else 0
            if size <= 0:
                raise Exception("file empty aayi")
            if size < 1024:
                with open(temp_path, "r", errors="ignore") as f:
                    snippet = f.read(120).replace("\n", " ")
                raise Exception(f"chhoti file ({size}B): {snippet[:60]}")

            os.replace(temp_path, path)
            print(f"✅ Downloaded via {label}: {size} bytes", flush=True)
            return path

        except asyncio.CancelledError:
            _cleanup()
            raise
        except Exception as error:
            errors.append(f"{label}: {error}")
            print(f"Download attempt failed via {label}: {error}", flush=True)

    _cleanup()
    raise Exception("Download fail. " + " | ".join(errors))

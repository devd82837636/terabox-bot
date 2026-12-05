import os
import re
import asyncio
from urllib.parse import parse_qs, quote, urlparse

import httpx

import config

# TeraBox Mobile App ka User-Agent (Isse block bypass karne ki koshish)
UA = "netdisk;P2SP;2.2.60.26;android-android;4.0;JSbridge4.4.0;PanClient"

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


def _clean_cookie(cookie):
    c = (cookie or "").strip().strip('"').strip("'").strip()
    if not c:
        return ""
    if "ndus" not in c.lower():
        c = "ndus=" + c.lstrip("=")
    if "lang=" not in c.lower():
        c = "lang=en; " + c
    return c.rstrip(";") + ";"


async def _share_download(client, host, surl, data, items, cookie):
    """shorturlinfo se mile data se asli download link (dlink) nikalta hai."""
    sign, ts = data.get("sign"), data.get("timestamp")
    shareid, uk = data.get("shareid"), data.get("uk")
    
    if not (sign and ts and shareid and uk):
        return [], f"{host} fields missing"

    headers = {
        "User-Agent": UA, 
        "Cookie": cookie, 
        "Referer": f"https://{host}/",
        "x-requested-with": "XMLHttpRequest"
    }
    
    js = ""
    try:
        pr = await client.get(f"https://{host}/s/1{surl}", headers=headers)
        m = re.search(r"fn%28%22([0-9A-Fa-f]+)%22%29", pr.text) or re.search(
            r"jsToken[\"']?\s*[:=]\s*[\"']([0-9A-Fa-f]+)[\"']", pr.text
        )
        js = m.group(1) if m else ""
    except Exception:
        pass
        
    out = []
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
            j = r.json()
            lst = j.get("list")
            dl = j.get("dlink") or ((lst[0].get("dlink") or None) if isinstance(lst, list) and lst and isinstance(lst[0], dict) else None)
            
            if isinstance(dl, str) and dl.startswith("http"):
                out.append({
                    "name": str(f.get("server_filename") or "terabox_file"),
                    "size": _size_to_bytes(f.get("size") or 0),
                    "download_url": dl,
                })
            else:
                err = j.get("errno")
                if err:
                    print(f"❌ share/download errno: {err} {j.get('errmsg')}", flush=True)
        except Exception as e:
            print(f"❌ share/download error: {e}", flush=True)
            
    return out, ""


async def _direct_terabox(client, surl, cookie):
    if not cookie:
        return [], "TERABOX_COOKIE khali hai"
        
    reasons = []
    for host in ("www.terabox.com", "www.1024tera.com"):
        headers = {
            "User-Agent": UA, 
            "Cookie": cookie, 
            "Referer": f"https://{host}/",
            "x-requested-with": "XMLHttpRequest"
        }
        
        try:
            r = await client.get(
                f"https://{host}/api/shorturlinfo",
                params={
                    "shorturl": f"1{surl}", "root": "1", "web": "1",
                    "app_id": "250528", "channel": "dubox", "clienttype": "0",
                },
                headers=headers,
            )
            data = r.json()
        except Exception as e:
            reasons.append(f"{host} request error")
            continue
            
        if data.get("errno") not in (0, None):
            reasons.append(f"{host} info errno {data.get('errno')}")
            continue
            
        items = [f for f in (data.get("list") or []) if f.get("isdir") in (0, "0", None)]
        out = []
        
        # Agar list me direct dlink mil jaye
        for f in items:
            dlink = f.get("dlink")
            if isinstance(dlink, str) and dlink.startswith("http"):
                out.append({
                    "name": str(f.get("server_filename") or "terabox_file"),
                    "size": _size_to_bytes(f.get("size") or 0),
                    "download_url": dlink,
                })
                
        # Agar nahi mila, toh share/download se nikalne ki koshish karein
        if not out and items:
            out, _ = await _share_download(client, host, surl, data, items, cookie)
            
        if out:
            return out, ""
            
        reasons.append(f"{host} files mili par dlink nahi")
        
    return [], " | ".join(reasons)


async def get_files(url, cookie=""):
    normalized = find_link(url) or _normalize_url(url)
    if not normalized:
        raise Exception("Valid TeraBox link nahi mila.")

    timeout = httpx.Timeout(connect=30.0, read=45.0, write=30.0, pool=30.0)
    surl = _surl(normalized)
    if not surl:
        raise Exception("Link se ID nahi mili.")

    ck = _clean_cookie(cookie)

    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
        files, reason = await _direct_terabox(client, surl, ck)
        if files:
            print(f"✅ Resolved {len(files)} file(s) via App API", flush=True)
            return files
            
    raise Exception("TeraBox ne request block kar di hai. " + reason)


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
        # Download me bhi Mobile App UA aur header use kar rahe hain
        headers = {
            "User-Agent": UA,
            "Accept": "*/*",
            "Referer": "https://www.terabox.com/",
            "x-requested-with": "XMLHttpRequest"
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

import os
import re
import asyncio
from urllib.parse import parse_qs, quote, urlparse

import httpx


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)

# TeraBox desktop app jaisa User-Agent (kuch download servers yahi maangte hain)
APP_UA = "terabox;1.40.0.132;PC;PC-Windows;10.0.26100;WindowsTeraBox"

# --- WDZONE API (Primary Extractor) ---
WDZONE = "https://wdzone-terabox-api.vercel.app/api?url={url}"
PROXY = os.getenv("DOWNLOAD_PROXY", "").strip()

# --- HEXA API (Backup Extractor) ---
HEXA_ENDPOINT = os.getenv(
    "HEXA_ENDPOINT",
    "https://hexastore.apps.mistral.run/v1/extract",
).strip()

# Key code me nahi rakhi. Sirf Render Environment se aayegi.
# Khali ho to Hexa skip ho jata hai.
HEXA_API_KEY = os.getenv("HEXA_API_KEY", "").strip()


# Known TeraBox aur mirror domains.
TERABOX_HOSTS = (
    "terabox.com", "teraboxapp.com", "terabox.app", "terabox.club",
    "terabox.fun", "terabox.link", "terabox.click", "terabox.tech",
    "terabox1.com", "iterabox.com", "freeterabox.com", "teraboxfree.com",
    "teraboxlite.com", "1024terabox.com", "1024-terabox.com", "1024tera.com",
    "1024tera.co", "tera1024box.com", "terafileshare.com", "teraboxshare.com",
    "teraboxsharefile.com", "terashareus.com", "terashare.me",
    "terasharelink.com", "terasharefile.com", "teraboxlink.com",
    "teraboxurl.com", "teraboxfile.com", "teraboxshort.com",
    "teraboxshortlink.com", "urlshortterabox.com", "teraboxdownloader.online",
    "terafile.co", "4funbox.com", "4funbox.co", "4funbox.in", "fancybox.in",
    "mirrobox.com", "momerybox.com", "nephobox.com", "tibibox.com",
    "gibibox.com", "goaibox.com", "joybox.cc", "pebibox.com",
    "bestclouddrive.com", "dubox.com", "dubox.cc", "gcloud.live",
    "xtrabox.com", "boxlink.me",
)

BRAND_HINTS = (
    "tera", "4funbox", "mirrobox", "nephobox", "momerybox", "tibibox",
    "dubox", "gibibox", "goaibox", "joybox", "pebibox", "fancybox",
    "bestclouddrive",
)

SHARE_PATHS = (
    "/s/", "/wap/share/", "/sharing/", "/web/share/", "/share/link",
    "/share/init", "/yun/",
)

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

    share_path = (
        path.startswith(SHARE_PATHS)
        or "surl=" in query
    )

    if _known_host(host):
        return True

    domain_name = _second_level_domain(host)
    return share_path and any(
        hint in domain_name for hint in BRAND_HINTS
    )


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
        query = parse_qs(parsed.query)
        surl = (query.get("surl") or [""])[0]
        if surl:
            return surl[1:] if surl.startswith("1") else surl
    except Exception:
        pass

    match = re.search(r"/s/1([\w-]+)", url, re.IGNORECASE)
    if match:
        return match.group(1)

    match = re.search(r"/s/([\w-]+)", url, re.IGNORECASE)
    if match:
        value = match.group(1)
        return value[1:] if value.startswith("1") else value

    return None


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

    match = re.match(
        r"^([\d.]+)\s*(B|KB|KIB|MB|MIB|GB|GIB|TB|TIB)$",
        text,
        re.IGNORECASE,
    )

    if not match:
        return 0

    number = float(match.group(1))
    unit = match.group(2).upper()

    multipliers = {
        "B": 1, "KB": 1024, "KIB": 1024, "MB": 1024 ** 2,
        "MIB": 1024 ** 2, "GB": 1024 ** 3, "GIB": 1024 ** 3,
        "TB": 1024 ** 4, "TIB": 1024 ** 4,
    }

    return int(number * multipliers.get(unit, 1))


def _thumbnail(item):
    thumb = (
        item.get("thumbnail")
        or item.get("thumb")
        or item.get("thumbnails")
        or item.get("image")
    )

    if isinstance(thumb, str) and thumb.startswith("http"):
        return thumb

    if isinstance(thumb, dict):
        for key in ("url3", "url2", "url1", "icon"):
            value = thumb.get(key)
            if isinstance(value, str) and value.startswith("http"):
                return value

    return None


# ============ Parser for WDZONE ============
def _parse_wdzone(j):
    info = next((v for k, v in j.items() if "extracted" in str(k).lower()), None)
    if isinstance(info, dict):
        info = [info]
    out = []
    for f in info or []:
        if not isinstance(f, dict):
            continue
        low = {str(k).lower(): v for k, v in f.items()}

        def pick(word):
            for k, v in low.items():
                if word in k and v:
                    return v

        url = pick("direct download link") or pick("download")
        if not (isinstance(url, str) and url.startswith("http")):
            continue
        out.append({
            "name": str(pick("title") or "terabox_file"),
            "size": _size_to_bytes(pick("size") or 0),
            "download_url": url,
            "thumb": None,
        })
    return out


# ============ Parser for HEXA (Backup) ============
def _parse_files(data):
    items = (
        data.get("files")
        or data.get("list")
        or []
    )

    if isinstance(items, dict):
        items = [items]

    output = []

    for item in items:
        if not isinstance(item, dict):
            continue

        is_dir = item.get("is_dir", item.get("isdir", False))
        if str(is_dir).lower() in ("1", "true", "yes"):
            continue

        download_url = (
            item.get("download_link")
            or item.get("download_url")
            or item.get("direct_link")
            or item.get("dlink")
        )

        if not isinstance(download_url, str):
            continue

        download_url = download_url.strip()

        if not download_url.startswith(("http://", "https://")):
            continue

        name = (
            item.get("name")
            or item.get("server_filename")
            or item.get("filename")
            or "terabox_file"
        )

        size = (
            _size_to_bytes(item.get("size"))
            or _size_to_bytes(item.get("size_bytes"))
            or _size_to_bytes(item.get("size_formatted"))
            or _size_to_bytes(item.get("file_size"))
        )

        output.append({
            "name": str(name),
            "size": size,
            "download_url": download_url,
            "thumb": _thumbnail(item),
        })

    return output


LAST_NOTE = ""  # kis extractor se link aaya (error message me dikhega)


# ============ COOKIE HELPER ============
def _clean_cookie(cookie):
    """'ndus=...' ya sirf value, dono chalega. 'lang=en; ndus=...;' format banata hai."""
    c = (cookie or "").strip().strip('"').strip("'").strip()
    if not c:
        return ""
    if "ndus" not in c.lower():
        c = "ndus=" + c.lstrip("=")
    if "lang=" not in c.lower():
        c = "lang=en; " + c
    return c.rstrip(";") + ";"


# ============ TERABOXDL (cookie wala extractor) ============
def _tdl_sync(link, cookie):
    from TeraboxDL import TeraboxDL  # pip: terabox-downloader
    return TeraboxDL(cookie).get_file_info(link)


async def _teraboxdl(link, cookie):
    """(files, reason). Tumhari ndus cookie se link nikalta hai."""
    if not cookie:
        return [], "TERABOX_COOKIE khali hai"
    try:
        info = await asyncio.to_thread(_tdl_sync, link, cookie)
    except ImportError:
        return [], "terabox-downloader install nahi hai (requirements.txt)"
    except Exception as e:
        return [], f"error: {str(e)[:80]}"

    items = info if isinstance(info, list) else [info]
    out = []
    first_err = ""
    for it in items:
        if not isinstance(it, dict):
            continue
        if it.get("error"):
            first_err = first_err or str(it["error"])[:80]
            continue
        url = it.get("download_link")
        if isinstance(url, str) and url.startswith("http"):
            out.append({
                "name": str(it.get("file_name") or "terabox_file"),
                "size": int(it.get("sizebytes") or 0) or _size_to_bytes(it.get("file_size")),
                "download_url": url,
                "thumb": it.get("thumbnail") if isinstance(it.get("thumbnail"), str) else None,
            })
    if out:
        return out, ""
    return [], first_err or "download_link nahi mila"


# ============ WDZONE API CALL ============
async def _wdzone(client, link):
    """(files, reason) return karta hai. reason = fail hone ki wajah."""
    api = WDZONE.format(url=link)
    tries = [("direct", api)]
    if PROXY:
        tries.append(("proxy", PROXY.rstrip("/") + "/?url=" + quote(api, safe="")))

    reasons = []
    for label, a in tries:
        try:
            r = await client.get(a, headers={"User-Agent": UA})
            body = r.text[:150].replace("\n", " ")
            print(f"wdzone {label} {r.status_code}: {body}", flush=True)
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


async def _hexa(client, link):
    """(files, reason). 429/401/403 par retry nahi karta."""
    headers = {
        "X-API-Key": HEXA_API_KEY,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": UA,
    }
    try:
        r = await client.post(HEXA_ENDPOINT, headers=headers, json={"url": link})
    except Exception as e:
        return [], f"error: {str(e)[:60]}"

    if r.status_code in (401, 403):
        return [], f"key invalid/denied ({r.status_code})"
    if r.status_code == 429:
        return [], "rate limit (429)"
    if r.status_code >= 400:
        return [], f"HTTP {r.status_code}: {r.text[:80]}"

    try:
        data = r.json()
    except Exception:
        return [], "JSON nahi mila"
    if not isinstance(data, dict) or not data.get("ok"):
        err = data.get("error") or data.get("message") if isinstance(data, dict) else None
        return [], str(err or "resolve nahi hua")[:80]

    files = _parse_files(data)
    if not files:
        return [], "download_link nahi mila"
    return files, ""


# ============ MAIN GET_FILES FUNCTION ============
async def get_files(url, cookie=""):
    global LAST_NOTE
    LAST_NOTE = ""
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

        # 0. TeraboxDL (tumhari cookie se) - sabse pehle
        ck = _clean_cookie(cookie)
        tdl_links = []
        if surl:
            tdl_links = [f"https://www.terabox.app/s/1{surl}",
                         f"https://www.1024terabox.com/s/1{surl}"]
        tdl_reason = "link se ID nahi mili"
        for link in tdl_links:
            files, reason = await _teraboxdl(link, ck)
            if files:
                print(f"✅ TeraboxDL resolved {len(files)} file(s)", flush=True)
                LAST_NOTE = "via TeraboxDL"
                return files
            tdl_reason = reason
            print(f"TeraboxDL fail: {reason}", flush=True)
        problems.append("cookie-api: " + tdl_reason)

        # 1. WDZONE
        wd_reasons = []
        for link in cands:
            files, reason = await _wdzone(client, link)
            if files:
                print(f"✅ wdzone resolved {len(files)} file(s)", flush=True)
                LAST_NOTE = f"via wdzone (TeraboxDL fail: {tdl_reason})"
                return files
            wd_reasons.append(reason)
        problems.append("wdzone: " + (wd_reasons[0] if wd_reasons else "fail"))

        # 2. HEXA (backup, sirf agar HEXA_API_KEY env me ho)
        if HEXA_API_KEY:
            print("⚠️ wdzone fail, Hexa try kar rahe hain...", flush=True)
            files, reason = await _hexa(client, normalized)
            if files:
                print(f"✅ Hexa resolved {len(files)} file(s)", flush=True)
                LAST_NOTE = f"via Hexa (TeraboxDL fail: {tdl_reason})"
                return files
            problems.append("hexa: " + reason)

    raise Exception(
        "Link resolve nahi hua (share private/expired ho sakta hai). "
        + " | ".join(problems)
    )


async def download(
    url,
    cookie="",
    path="file",
    progress=None,
    proxy="",
):
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise Exception("Download URL invalid ya khali hai.")

    proxy = str(proxy or "").strip().rstrip("/")

    cookie = _clean_cookie(cookie)

    # (label, url, cookie?, user-agent)
    targets = []
    if cookie:
        targets.append(("direct+cookie", url, True, UA))
        targets.append(("direct+cookie+app-ua", url, True, APP_UA))
    targets.append(("direct", url, False, UA))
    targets.append(("direct+app-ua", url, False, APP_UA))
    if proxy:
        proxied = f"{proxy}/?url={quote(url, safe='')}"
        if cookie:
            targets.append(("proxy+cookie", proxied, True, UA))
        targets.append(("proxy", proxied, False, UA))

    temp_path = path + ".part"
    errors = []

    def _cleanup():
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass

    for label, fetch_url, send_cookie, agent in targets:
        _cleanup()

        headers = {
            "User-Agent": agent,
            "Accept": "*/*",
            "Connection": "keep-alive",
            "Referer": "https://www.terabox.com/",
            "Range": "bytes=0-",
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

                    # Error page / JSON aaya to uska text dikhao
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
                        print(
                            f"❌ {label}: HTTP {response.status_code} "
                            f"{ctype} :: {snippet}",
                            flush=True,
                        )
                        raise Exception(
                            f"HTTP {response.status_code} {ctype.split(';')[0]} "
                            f"{snippet[:60]}".strip()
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

            # Chhoti file (<1KB) = error page, asli file nahi
            if size < 1024:
                with open(temp_path, "r", errors="ignore") as f:
                    snippet = f.read(120).replace("\n", " ")
                print(f"❌ {label}: chhoti file {size}B :: {snippet}", flush=True)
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
    raise Exception(f"Download fail [{LAST_NOTE}]. " + " | ".join(errors))

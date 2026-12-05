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

# --- WDZONE API (Primary Extractor) ---
WDZONE = "https://wdzone-terabox-api.vercel.app/api?url={url}"
PROXY = os.getenv("DOWNLOAD_PROXY", "").strip()

# --- HEXA API (Backup Extractor) ---
HEXA_ENDPOINT = os.getenv(
    "HEXA_ENDPOINT",
    "https://hexastore.apps.mistral.run/v1/extract",
).strip()

HEXA_API_KEY = os.getenv(
    "HEXA_API_KEY",
    "hx_free_tipAizb22YVWHJ1G0b-J-_kw-82El9eb",
).strip()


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


# ============ WDZONE API CALL ============
async def _wdzone(client, link):
    api = WDZONE.format(url=link)
    tries = [("direct", api)]
    if PROXY:
        tries.append(("proxy", PROXY.rstrip("/") + "/?url=" + quote(api, safe="")))
    for label, a in tries:
        try:
            r = await client.get(a, headers={"User-Agent": UA})
            print(f"wdzone {label} {r.status_code}: {r.text[:150]}", flush=True)
            files = _parse_wdzone(r.json())
            if files:
                return files
        except Exception as e:
            print(f"wdzone {label} error: {e}", flush=True)
    return []


# ============ MAIN GET_FILES FUNCTION ============
async def get_files(url, cookie=""):
    normalized = find_link(url) or _normalize_url(url)

    if not normalized:
        raise Exception("Valid TeraBox link nahi mila.")

    timeout = httpx.Timeout(
        connect=30.0,
        read=45.0,
        write=30.0,
        pool=30.0,
    )

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=timeout,
    ) as client:
        
        # --- 1. TRY WDZONE FIRST ---
        surl = _surl(normalized)
        cands = ([f"https://terasharelink.com/s/1{surl}",
                  f"https://www.1024tera.com/s/1{surl}"] if surl else [normalized])
        
        for link in cands:
            files = await _wdzone(client, link)
            if files:
                print(f"✅ wdzone resolved {len(files)} file(s)", flush=True)
                return files

        print("⚠️ wdzone fail ho gaya, ab Hexa API try kar rahe hain...", flush=True)

        # --- 2. TRY HEXA AS BACKUP ---
        if not HEXA_API_KEY:
            raise Exception("HEXA_API_KEY missing hai. Render Environment me key add karo.")

        headers = {
            "X-API-Key": HEXA_API_KEY,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": UA,
        }

        payload = {"url": normalized}
        last_error = "Unknown extractor error"

        for attempt in range(3):
            try:
                response = await client.post(
                    HEXA_ENDPOINT,
                    headers=headers,
                    json=payload,
                )

                if response.status_code == 401:
                    raise Exception("Extractor API key invalid hai. Nayi HEXA_API_KEY chahiye.")
                if response.status_code == 403:
                    raise Exception("Extractor API access denied. Nayi API key try karo.")
                if response.status_code == 429:
                    raise Exception("Free extractor API rate limit khatam. Thodi der baad try karo.")
                if response.status_code >= 400:
                    body = response.text[:200].replace("\n", " ")
                    raise Exception(f"Extractor HTTP {response.status_code}: {body}")

                try:
                    data = response.json()
                except Exception:
                    body = response.text[:200].replace("\n", " ")
                    raise Exception(f"Extractor ne JSON nahi diya: {body}")

                if not isinstance(data, dict):
                    raise Exception("Extractor response invalid hai.")

                if not data.get("ok"):
                    api_error = (
                        data.get("error")
                        or data.get("message")
                        or "Extractor ne link resolve nahi kiya."
                    )
                    raise Exception(str(api_error))

                files = _parse_files(data)

                if not files:
                    raise Exception("Extractor ne file metadata diya, lekin download_link nahi diya.")

                print(f"✅ Hexa resolved {len(files)} file(s)", flush=True)
                return files

            except Exception as error:
                last_error = str(error)
                print(f"Hexa attempt {attempt + 1}/3 failed: {last_error}", flush=True)
                if attempt < 2:
                    await asyncio.sleep(attempt + 1)

    raise Exception(f"Download link resolve nahi hua: {last_error}")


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

    targets = []

    if proxy:
        targets.append(
            ("Cloudflare proxy", f"{proxy}/?url={quote(url, safe='')}", True) # Proxy ko bhi cookie bhejenge
        )

    targets.append(("Direct TeraBox", url, True))

    temp_path = path + ".part"
    errors = []

    for label, fetch_url, send_cookie in targets:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass

        headers = {
            "User-Agent": UA,
            "Accept": "*/*",
            "Connection": "keep-alive",
        }

        if send_cookie:
            headers["Referer"] = "https://www.terabox.com/"
            if cookie:
                headers["Cookie"] = cookie

        timeout = httpx.Timeout(
            connect=30.0,
            read=None,
            write=30.0,
            pool=30.0,
        )

        try:
            async with httpx.AsyncClient(
                follow_redirects=True,
                timeout=timeout,
                headers=headers,
            ) as client:

                async with client.stream("GET", fetch_url) as response:
                    if response.status_code in (401, 403):
                        raise Exception(f"HTTP {response.status_code}")
                    if response.status_code == 404:
                        raise Exception("HTTP 404: download link expire ho gaya")
                    if response.status_code >= 400:
                        raise Exception(f"HTTP {response.status_code}")

                    total = int(response.headers.get("content-length", "0") or 0)
                    downloaded = 0

                    with open(temp_path, "wb") as file:
                        async for chunk in response.aiter_bytes(chunk_size=512 * 1024):
                            if not chunk:
                                continue
                            file.write(chunk)
                            downloaded += len(chunk)

                            if progress:
                                await progress(downloaded, total)

            if not os.path.exists(temp_path):
                raise Exception("Downloaded file create nahi hui.")

            downloaded_size = os.path.getsize(temp_path)

            if downloaded_size <= 0:
                raise Exception("Downloaded file empty hai.")
                
            # --- NAYA LOGIC: Agar file 1KB se choti hai ---
            if downloaded_size < 1024:
                error_content = ""
                try:
                    with open(temp_path, "r", errors="ignore") as f:
                        error_content = f.read()[:200] # Pehle 200 characters
                except:
                    pass
                print(f"❌ Corrupt file from {label}. Content: {error_content}", flush=True)
                raise Exception(f"TeraBox error (Bypass/Expired) via {label}")
            # ----------------------------------------------

            os.replace(temp_path, path)
            print(f"✅ Downloaded through {label}: {downloaded_size} bytes", flush=True)
            return path

        except asyncio.CancelledError:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            raise

        except Exception as error:
            errors.append(f"{label}: {error}")
            print(f"Download attempt failed via {label}: {error}", flush=True)

    if os.path.exists(temp_path):
        try:
            os.remove(temp_path)
        except Exception:
            pass

    raise Exception("Download fail hua. " + " | ".join(errors))

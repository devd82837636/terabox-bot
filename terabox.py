import re
import json
import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

TERABOX_DOMAINS = [
    "terabox.com", "terabox.app", "teraboxapp.com", "terabox.fun",
    "terabox.co", "terabox.es", "terabox.cc", "teraboxcloud.com",
    "1024terabox.com", "1024tera.com", "1024tera.co",
    "teraboxlink.com", "terasharelink.com", "teraboxshare.com",
    "terafileshare.com", "terasharefile.com", "teraboxurl.com",
    "teraboxdownload.com", "nephobox.com", "4funbox.com", "4funbox.co",
    "mirrobox.com", "momerybox.com", "tibibox.com", "freeterabox.com",
    "gibibox.com", "goaibox.com", "teraboxdrive.com", "teralink.com",
]

_DOMAIN_ALT = "|".join(d.replace(".", r"\.") for d in TERABOX_DOMAINS)
TERABOX_RE = re.compile(
    r"https?://[^\s/]*(?:" + _DOMAIN_ALT + r"|tera[a-z]*box[a-z]*\.[a-z]+)/\S+",
    re.IGNORECASE,
)

# Public extractor API (cookie ki zarurat nahi). {url} me normalized link jayega.
PUBLIC_APIS = [
    "https://wdzone-terabox-api.vercel.app/api?url={url}",
]

DEBUG = []


def _log(m):
    DEBUG.append(str(m))


def find_link(text):
    m = TERABOX_RE.search(text or "")
    return m.group(0) if m else None


def _surl(url):
    if not url:
        return None
    m = re.search(r"[?&]surl=1?([\w-]+)", url)
    if m:
        return m.group(1)
    m = re.search(r"/s/1([\w-]+)", url)
    if m:
        return m.group(1)
    m = re.search(r"/s/([\w-]+)", url)
    if m:
        return m.group(1)
    return None


def _parse_size(v):
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip()
    if s.isdigit():
        return int(s)
    m = re.match(r"([\d.]+)\s*([KMGT]?B)", s, re.I)
    if not m:
        return 0
    mult = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}
    return int(float(m.group(1)) * mult.get(m.group(2).upper(), 1))


def _pick(d, keys):
    low = {str(k).lower(): v for k, v in d.items()}
    for k in keys:
        if k.lower() in low and low[k.lower()]:
            return low[k.lower()]
    return None


NAME_KEYS = ["📂 title", "title", "server_filename", "file_name", "filename", "name"]
URL_KEYS = ["🔽 direct download link", "direct download link", "dlink",
            "direct_link", "download_link", "url", "link"]
SIZE_KEYS = ["📏 size", "size", "file_size"]


def _parse_api(j):
    """wdzone-style JSON se files nikalo."""
    info = None
    for k in j:
        if "extracted" in str(k).lower():
            info = j[k]
            break
    if not info:
        return []
    if isinstance(info, dict):
        info = [info]
    out = []
    for f in info:
        if not isinstance(f, dict):
            continue
        url = _pick(f, URL_KEYS)
        if isinstance(url, dict):
            url = next((v for v in url.values()
                        if isinstance(v, str) and v.startswith("http")), None)
        if not (isinstance(url, str) and url.startswith("http")):
            continue
        out.append({
            "name": str(_pick(f, NAME_KEYS) or "file"),
            "size": _parse_size(_pick(f, SIZE_KEYS) or 0),
            "download_url": url,
            "thumb": None,
        })
    return out


async def get_files(url, cookie=""):
    """
    Return: list of {name, size, download_url, thumb}
    cookie yahan use nahi hota (public API se chalta hai).
    """
    DEBUG.clear()
    surl = _surl(url)
    if not surl:
        # short link ho to follow karke surl nikalo
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=30) as c:
                r = await c.get(url, headers={"User-Agent": UA})
                surl = _surl(str(r.url))
        except Exception as e:
            _log(f"follow: {e}")
    if not surl:
        raise Exception("Link se file ID (surl) nahi mili.")

    # Ye domains API par kaam karte hain. terabox.com/1024terabox.com null dete hain.
    candidates = [
        f"https://terasharelink.com/s/1{surl}",
        f"https://www.1024tera.com/s/1{surl}",
    ]

    async with httpx.AsyncClient(follow_redirects=True, timeout=50) as c:
        for tpl in PUBLIC_APIS:
            for link in candidates:
                api = tpl.format(url=link)
                try:
                    r = await c.get(api, headers={"User-Agent": UA})
                    j = r.json()
                except Exception as e:
                    _log(f"{api[:40]}: {e}")
                    continue
                files = _parse_api(j)
                if files:
                    return files
                _log(f"{link.split('//')[1][:25]}: extracted null")

    print("TeraBox debug:\n" + "\n".join(DEBUG), flush=True)
    raise Exception("Download link nahi mila (share private/expired ya API down).")


async def download(url, cookie="", path="file", progress=None, proxy=""):
    """
    File disk pe stream karo.
    proxy diya ho to uske through download hota hai (Render IP block ke liye).
    """
    if not url or not str(url).startswith("http"):
        raise Exception("Download link khali hai.")

    headers = {"User-Agent": UA, "Accept": "*/*",
               "Referer": "https://www.terabox.com/"}

    # proxy set ho to usko aage laga do: https://proxy/?url=<dlink>
    fetch_url = url
    if proxy:
        from urllib.parse import quote
        fetch_url = proxy.rstrip("/") + "/?url=" + quote(url, safe="")

    client_kw = {"follow_redirects": True, "timeout": None, "headers": headers}
    async with httpx.AsyncClient(**client_kw) as c:
        async with c.stream("GET", fetch_url) as r:
            if r.status_code in (401, 403):
                raise Exception(
                    f"HTTP {r.status_code}: TeraBox ne Render ke IP se download block "
                    "kiya. DOWNLOAD_PROXY set karo (neeche Cloudflare worker)."
                )
            r.raise_for_status()
            total = int(r.headers.get("content-length", 0))
            done = 0
            with open(path, "wb") as fp:
                async for chunk in r.aiter_bytes(1024 * 512):
                    fp.write(chunk)
                    done += len(chunk)
                    if progress:
                        await progress(done, total)
    return path

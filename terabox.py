import re
import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# Saare known TeraBox mirror domains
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

# URL pakadne ka regex: upar wale domains + koi bhi "tera...box" host
_DOMAIN_ALT = "|".join(d.replace(".", r"\.") for d in TERABOX_DOMAINS)
TERABOX_RE = re.compile(
    r"https?://[^\s/]*(?:" + _DOMAIN_ALT + r"|tera[a-z]*box[a-z]*\.[a-z]+)/\S+",
    re.IGNORECASE,
)

# API in hosts par try hogi (pehla fail -> agla)
API_HOSTS = ["https://www.terabox.com", "https://www.1024tera.com",
             "https://www.terabox.app"]


def find_link(text):
    m = TERABOX_RE.search(text or "")
    return m.group(0) if m else None


def _surl(url):
    """
    Har tarah ke link se share ID (surl) nikalo:
      /s/1ABC...           -> ABC...
      ?surl=ABC... / &surl -> ABC...
      /sharing/link?surl=  -> wahi
      /wap/share/filelist?surl=1ABC -> ABC
    """
    if not url:
        return None
    m = re.search(r"[?&]surl=1?([\w-]+)", url)
    if m:
        return m.group(1)
    m = re.search(r"/s/1([\w-]+)", url)
    if m:
        return m.group(1)
    # Kabhi kabhi /s/ ke baad bina '1' ke hota hai
    m = re.search(r"/s/([\w-]+)", url)
    if m:
        return m.group(1)
    return None


def _headers(cookie, host):
    return {
        "User-Agent": UA,
        "Cookie": cookie,
        "Accept": "application/json, text/plain, */*",
        "Referer": f"{host}/",
        "Origin": host,
    }


def _find_js_token(html):
    for pat in (r'fn%28%22(.*?)%22%29', r'fn\("(.*?)"\)',
                r'"jsToken"\s*:\s*"(.*?)"', r'jsToken%22%3A%22(.*?)%22'):
        m = re.search(pat, html)
        if m and m.group(1):
            return m.group(1)
    return None


def _find_logid(html):
    m = re.search(r'dp-logid=([^&"\']+)', html)
    return m.group(1) if m else ""


def _parse(lst):
    files = []
    for f in lst:
        if str(f.get("isdir")) == "1":
            continue
        thumbs = f.get("thumbs") or {}
        files.append({
            "name": f.get("server_filename") or f.get("filename") or "file",
            "size": int(f.get("size", 0) or 0),
            "download_url": f.get("dlink") or "",
            "thumb": thumbs.get("url3") or thumbs.get("url2") or thumbs.get("url1"),
        })
    return files


async def _via_share_list(c, surl, cookie, host):
    """Naya tareeka: share page -> jsToken -> /share/list (dlink deta hai)."""
    page = await c.get(f"{host}/sharing/link?surl={surl}",
                       headers=_headers(cookie, host))
    html = page.text
    js_token = _find_js_token(html)
    if not js_token:
        raise Exception("jsToken nahi mila (cookie expire/login nahi)")
    logid = _find_logid(html)

    params = {
        "app_id": "250528", "web": "1", "channel": "dubox", "clienttype": "0",
        "jsToken": js_token, "dp-logid": logid,
        "page": "1", "num": "100", "by": "name", "order": "asc",
        "site_referer": f"{host}/sharing/link?surl={surl}",
        "shorturl": surl, "root": "1",
    }
    r = await c.get(f"{host}/share/list", params=params,
                    headers=_headers(cookie, host))
    j = r.json()
    if j.get("errno") != 0 or not j.get("list"):
        raise Exception(f"share/list errno={j.get('errno')}")
    return _parse(j["list"])


async def _via_shorturlinfo(c, surl, cookie, host):
    """Purana tareeka (backup)."""
    params = {
        "app_id": "250528", "web": "1", "channel": "dubox",
        "clienttype": "0", "root": "1", "shorturl": f"1{surl}",
    }
    r = await c.get(f"{host}/api/shorturlinfo", params=params,
                    headers=_headers(cookie, host))
    j = r.json()
    if j.get("errno") != 0 or not j.get("list"):
        raise Exception(f"shorturlinfo errno={j.get('errno')}")
    return _parse(j["list"])


async def get_files(url, cookie):
    """
    Return: list of {name, size, download_url, thumb}
    Sirf wahi files jinka http download link mila.
    """
    if not cookie:
        raise Exception("TERABOX_COOKIE khali hai. Render Environment me daalo.")

    async with httpx.AsyncClient(follow_redirects=True, timeout=40) as c:
        # Kisi bhi mirror/short link ko asli URL tak follow karo
        final_url = url
        try:
            r = await c.get(url, headers={"User-Agent": UA})
            final_url = str(r.url)
        except Exception:
            pass

        surl = _surl(final_url) or _surl(url)
        if not surl:
            raise Exception("Link se file ID (surl) nahi mili. Link galat ya private hai.")

        errors = []
        for host in API_HOSTS:
            for method in (_via_share_list, _via_shorturlinfo):
                try:
                    files = await method(c, surl, cookie, host)
                except Exception as e:
                    errors.append(f"{host.split('//')[1]} {method.__name__}: {e}")
                    continue
                good = [f for f in files if str(f["download_url"]).startswith("http")]
                if good:
                    return good
                errors.append(f"{host.split('//')[1]} {method.__name__}: dlink khali")

        print("TeraBox debug:\n" + "\n".join(errors))
        raise Exception("Download link nahi mila. Cookie expire ho sakti hai, nayi ndus daalo.")


async def download(url, cookie, path, progress=None):
    """File disk pe stream karo. progress(done, total) optional."""
    if not url or not str(url).startswith("http"):
        raise Exception("Download link khali hai.")
    headers = {"User-Agent": UA, "Cookie": cookie,
               "Referer": "https://www.terabox.com/"}
    async with httpx.AsyncClient(follow_redirects=True, timeout=None,
                                 headers=headers) as c:
        async with c.stream("GET", url) as r:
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

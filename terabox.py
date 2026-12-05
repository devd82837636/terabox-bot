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

API_HOSTS = ["https://www.terabox.com", "https://www.1024tera.com"]

DEBUG = []


def _log(msg):
    DEBUG.append(str(msg))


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


def _headers(cookie, host, referer=None):
    return {
        "User-Agent": UA,
        "Cookie": cookie,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": referer or f"{host}/",
        "Origin": host,
        "X-Requested-With": "XMLHttpRequest",
    }


def _json(r, label):
    try:
        return r.json()
    except Exception:
        body = (r.text or "")[:60].replace("\n", " ")
        raise Exception(f"{label}: JSON nahi (HTTP {r.status_code}) {body}")


def _find_js_token(html):
    for pat in (r'fn%28%22(.*?)%22%29', r'fn\("(.*?)"\)',
                r'"jsToken"\s*:\s*"(.*?)"', r'jsToken%22%3A%22(.*?)%22'):
        m = re.search(pat, html)
        if m and m.group(1):
            return m.group(1)
    return None


def _find_logid(html):
    for pat in (r'dp-logid=([^&"\'\s]+)', r'"logid"\s*:\s*"([^"]+)"'):
        m = re.search(pat, html)
        if m:
            return m.group(1)
    return ""


def _base(token, logid):
    return {
        "app_id": "250528", "web": "1", "channel": "dubox", "clienttype": "0",
        "jsToken": token, "dp-logid": logid,
    }


# ---------- share page se jsToken + logid ----------
async def _tokens(c, surl, cookie, host):
    for u in (f"{host}/sharing/link?surl={surl}", f"{host}/s/1{surl}"):
        try:
            r = await c.get(u, headers=_headers(cookie, host))
        except Exception as e:
            _log(f"{host} page: {e}")
            continue
        token = _find_js_token(r.text)
        if token:
            return token, _find_logid(r.text)
    raise Exception("jsToken nahi mila (cookie expire ya login nahi)")


# ---------- shareid + uk ----------
async def _meta(c, surl, cookie, host, token, logid):
    p = _base(token, logid)
    p.update({"shorturl": f"1{surl}", "root": "1"})
    r = await c.get(f"{host}/api/shorturlinfo", params=p,
                    headers=_headers(cookie, host,
                                     f"{host}/sharing/link?surl={surl}"))
    j = _json(r, "shorturlinfo")
    if j.get("errno") != 0:
        raise Exception(f"shorturlinfo errno={j.get('errno')}")
    return j.get("shareid"), j.get("uk"), (j.get("list") or [])


# ---------- file list (fs_id ke saath) ----------
async def _list(c, surl, cookie, host, token, logid):
    p = _base(token, logid)
    p.update({
        "shorturl": surl, "root": "1", "page": "1", "num": "100",
        "by": "name", "order": "asc",
        "site_referer": f"{host}/sharing/link?surl={surl}",
    })
    r = await c.get(f"{host}/share/list", params=p,
                    headers=_headers(cookie, host,
                                     f"{host}/sharing/link?surl={surl}"))
    j = _json(r, "share/list")
    if j.get("errno") != 0 or not j.get("list"):
        raise Exception(f"share/list errno={j.get('errno')}")
    return j["list"]


# ---------- asli dlink ----------
async def _dlink(c, surl, cookie, host, token, logid, shareid, uk, fs_id):
    p = _base(token, logid)
    p.update({
        "shareid": str(shareid), "uk": str(uk), "primaryid": str(shareid),
        "product": "share", "nozip": "0", "type": "dlink",
        "fid_list": json.dumps([int(fs_id)]),
    })
    ref = f"{host}/sharing/link?surl={surl}"
    last = ""
    for path in ("/share/download", "/api/sharedownload"):
        try:
            r = await c.get(f"{host}{path}", params=p,
                            headers=_headers(cookie, host, ref))
            j = _json(r, path)
        except Exception as e:
            last = str(e)
            continue
        if j.get("errno") != 0:
            last = f"{path} errno={j.get('errno')}"
            continue
        dl = j.get("dlink")
        if not dl and j.get("list"):
            dl = (j["list"][0] or {}).get("dlink")
        if dl:
            return dl
        last = f"{path}: dlink khali"
    raise Exception(last or "dlink nahi mila")


def _item(f, dlink=""):
    thumbs = f.get("thumbs") or {}
    return {
        "name": f.get("server_filename") or f.get("filename") or "file",
        "size": int(f.get("size", 0) or 0),
        "download_url": dlink,
        "thumb": thumbs.get("url3") or thumbs.get("url2"),
    }


async def _host_try(c, surl, cookie, host):
    token, logid = await _tokens(c, surl, cookie, host)

    shareid, uk, meta_list = await _meta(c, surl, cookie, host, token, logid)

    # files: pehle share/list, na chale to shorturlinfo wali list
    try:
        raw = await _list(c, surl, cookie, host, token, logid)
    except Exception as e:
        _log(f"{host} list: {e}")
        raw = meta_list

    files = [f for f in raw if str(f.get("isdir")) != "1"]
    if not files:
        raise Exception("koi file nahi (folder/private link)")

    out = []
    for f in files:
        dl = f.get("dlink") or ""
        if not dl:
            try:
                dl = await _dlink(c, surl, cookie, host, token, logid,
                                  shareid, uk, f.get("fs_id"))
            except Exception as e:
                _log(f"{host} dlink({str(f.get('server_filename'))[:18]}): {e}")
        out.append(_item(f, dl))

    good = [f for f in out if str(f["download_url"]).startswith("http")]
    if not good:
        raise Exception("sabhi files ka dlink khali")
    return good


async def get_files(url, cookie):
    """Return: list of {name, size, download_url, thumb}"""
    if not cookie:
        raise Exception("TERABOX_COOKIE khali hai. Render Environment me daalo.")

    DEBUG.clear()
    async with httpx.AsyncClient(follow_redirects=True, timeout=40) as c:
        final_url = url
        try:
            r = await c.get(url, headers={"User-Agent": UA})
            final_url = str(r.url)
        except Exception:
            pass

        surl = _surl(final_url) or _surl(url)
        if not surl:
            raise Exception("Link se file ID (surl) nahi mili.")

        for host in API_HOSTS:
            try:
                return await _host_try(c, surl, cookie, host)
            except Exception as e:
                _log(f"{host}: {e}")

        print("TeraBox debug:\n" + "\n".join(DEBUG), flush=True)
        raise Exception("Download link nahi mila. Logs me TeraBox debug dekho.")


async def download(url, cookie, path, progress=None):
    """File disk pe stream karo. progress(done, total) optional."""
    if not url or not str(url).startswith("http"):
        raise Exception("Download link khali hai.")
    headers = {
        "User-Agent": UA,
        "Cookie": cookie,
        "Referer": "https://www.terabox.com/",
        "Accept": "*/*",
        "Connection": "keep-alive",
    }
    async with httpx.AsyncClient(follow_redirects=True, timeout=None,
                                 headers=headers) as c:
        async with c.stream("GET", url) as r:
            if r.status_code == 403:
                raise Exception("403: TeraBox ne download block kiya (server IP)")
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

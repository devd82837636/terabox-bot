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

# terabox.app region-block (errno 460030) deta hai, isliye hata diya
API_HOSTS = ["https://www.terabox.com", "https://www.1024tera.com"]

DEBUG = []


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
    }


def _json(r, label):
    """Safe JSON parse. HTML aaye to saaf error."""
    try:
        return r.json()
    except Exception:
        body = (r.text or "")[:80].replace("\n", " ")
        raise Exception(f"{label}: JSON nahi mila (HTTP {r.status_code}) {body}")


def _find_js_token(html):
    for pat in (r'fn%28%22(.*?)%22%29', r'fn\("(.*?)"\)',
                r'"jsToken"\s*:\s*"(.*?)"', r'jsToken%22%3A%22(.*?)%22'):
        m = re.search(pat, html)
        if m and m.group(1):
            return m.group(1)
    return None


# ---------- STEP 1: file list + shareid/uk ----------
async def _info(c, surl, cookie, host):
    params = {
        "app_id": "250528", "web": "1", "channel": "dubox",
        "clienttype": "0", "root": "1", "shorturl": f"1{surl}",
    }
    r = await c.get(f"{host}/api/shorturlinfo", params=params,
                    headers=_headers(cookie, host))
    j = _json(r, "shorturlinfo")
    if j.get("errno") != 0:
        raise Exception(f"shorturlinfo errno={j.get('errno')}")
    files = [f for f in (j.get("list") or []) if str(f.get("isdir")) != "1"]
    if not files:
        raise Exception("koi file nahi mili (folder ya private link)")
    return {
        "shareid": j.get("shareid"),
        "uk": j.get("uk"),
        "files": files,
    }


# ---------- STEP 2: sign + timestamp ----------
async def _sign(c, surl, cookie, host):
    params = {
        "surl": f"1{surl}", "fields": '["sign","timestamp"]',
        "channel": "dubox", "web": "1", "app_id": "250528", "clienttype": "0",
    }
    r = await c.get(f"{host}/share/tplconfig", params=params,
                    headers=_headers(cookie, host,
                                     f"{host}/sharing/link?surl={surl}"))
    j = _json(r, "tplconfig")
    data = j.get("data") or {}
    if j.get("errno") != 0 or not data.get("sign"):
        raise Exception(f"tplconfig errno={j.get('errno')} (sign nahi mila)")
    return data["sign"], data.get("timestamp")


# ---------- STEP 3: asli dlink ----------
async def _dlink(c, cookie, host, sign, ts, shareid, uk, fs_id, surl):
    params = {
        "app_id": "250528", "web": "1", "channel": "dubox", "clienttype": "0",
        "sign": sign, "timestamp": ts,
        "shareid": shareid, "uk": uk, "primaryid": shareid,
        "product": "share", "nozip": "0", "encrypt": "0",
        "fid_list": json.dumps([int(fs_id)]),
    }
    r = await c.get(f"{host}/share/download", params=params,
                    headers=_headers(cookie, host,
                                     f"{host}/sharing/link?surl={surl}"))
    j = _json(r, "share/download")
    if j.get("errno") != 0:
        raise Exception(f"share/download errno={j.get('errno')}")
    dl = j.get("dlink")
    if not dl and j.get("list"):
        dl = (j["list"][0] or {}).get("dlink")
    if not dl:
        raise Exception("share/download: dlink khali")
    return dl


# ---------- Backup: jsToken + share/list ----------
async def _share_list(c, surl, cookie, host):
    page = await c.get(f"{host}/sharing/link?surl={surl}",
                       headers=_headers(cookie, host))
    token = _find_js_token(page.text)
    if not token:
        raise Exception("jsToken nahi mila")
    params = {
        "app_id": "250528", "web": "1", "channel": "dubox", "clienttype": "0",
        "jsToken": token, "page": "1", "num": "100", "by": "name",
        "order": "asc", "shorturl": surl, "root": "1",
        "site_referer": f"{host}/sharing/link?surl={surl}",
    }
    r = await c.get(f"{host}/share/list", params=params,
                    headers=_headers(cookie, host,
                                     f"{host}/sharing/link?surl={surl}"))
    j = _json(r, "share/list")
    if j.get("errno") != 0 or not j.get("list"):
        raise Exception(f"share/list errno={j.get('errno')}")
    out = []
    for f in j["list"]:
        if str(f.get("isdir")) == "1" or not f.get("dlink"):
            continue
        thumbs = f.get("thumbs") or {}
        out.append({
            "name": f.get("server_filename", "file"),
            "size": int(f.get("size", 0) or 0),
            "download_url": f["dlink"],
            "thumb": thumbs.get("url3") or thumbs.get("url2"),
        })
    if not out:
        raise Exception("share/list: dlink khali")
    return out


async def _host_try(c, surl, cookie, host):
    """Ek host par pura 3-step flow."""
    # share page kholo (cookies warm up)
    try:
        await c.get(f"{host}/sharing/link?surl={surl}",
                    headers=_headers(cookie, host))
    except Exception:
        pass

    info = await _info(c, surl, cookie, host)
    sign, ts = await _sign(c, surl, cookie, host)

    out = []
    for f in info["files"]:
        thumbs = f.get("thumbs") or {}
        item = {
            "name": f.get("server_filename", "file"),
            "size": int(f.get("size", 0) or 0),
            "download_url": "",
            "thumb": thumbs.get("url3") or thumbs.get("url2"),
        }
        try:
            item["download_url"] = await _dlink(
                c, cookie, host, sign, ts,
                info["shareid"], info["uk"], f.get("fs_id"), surl,
            )
        except Exception as e:
            DEBUG.append(f"{host} dlink({item['name'][:20]}): {e}")
        out.append(item)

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
            # Main: 3-step sign flow
            try:
                return await _host_try(c, surl, cookie, host)
            except Exception as e:
                DEBUG.append(f"{host} signflow: {e}")
            # Backup: jsToken + share/list
            try:
                return await _share_list(c, surl, cookie, host)
            except Exception as e:
                DEBUG.append(f"{host} sharelist: {e}")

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
    }
    async with httpx.AsyncClient(follow_redirects=True, timeout=None,
                                 headers=headers) as c:
        async with c.stream("GET", url) as r:
            if r.status_code == 403:
                raise Exception("403: dlink block ho gaya (IP ya expired link)")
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

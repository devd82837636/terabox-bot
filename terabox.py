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

# Public extractor APIs (third-party, cookie nahi chahiye)
PUBLIC_APIS = [
    "https://wdzone-terabox-api.vercel.app/api?url={url}",
    "https://terabox.hnn.workers.dev/api?url={url}",
    "https://teraboxvideodownloader.nepcoderdevs.workers.dev/?url={url}",
]

DEBUG = []

NAME_KEYS = ("server_filename", "file_name", "filename", "name", "title",
             "📂 title", "📁 title")
URL_KEYS = ("dlink", "direct_link", "download_link", "downloadlink", "url",
             "link", "resolution", "fast_download_link",
             "🔽 direct download link", "direct download link")
SIZE_KEYS = ("size", "sizebytes", "file_size", "📏 size", "size_bytes")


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
    try:
        return r.json()
    except Exception:
        body = (r.text or "")[:50].replace("\n", " ")
        raise Exception(f"{label}: JSON nahi (HTTP {r.status_code}) {body}")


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
        if k in low and low[k]:
            return low[k]
    return None


def _deep_items(obj, out):
    """Kisi bhi JSON shape me se {name, url, size} wale dicts dhoondo."""
    if isinstance(obj, dict):
        url = _pick(obj, URL_KEYS)
        if isinstance(url, dict):
            url = next((v for v in url.values()
                        if isinstance(v, str) and v.startswith("http")), None)
        if isinstance(url, str) and url.startswith("http"):
            out.append({
                "name": str(_pick(obj, NAME_KEYS) or "file"),
                "size": _parse_size(_pick(obj, SIZE_KEYS) or 0),
                "download_url": url,
                "thumb": None,
            })
        for v in obj.values():
            _deep_items(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _deep_items(v, out)
    return out


# ---------- Rasta 1: public API ----------
async def _via_public(c, url):
    for tpl in PUBLIC_APIS:
        api = tpl.format(url=url)
        try:
            r = await c.get(api, headers={"User-Agent": UA}, timeout=45)
            j = _json(r, api.split("/")[2])
        except Exception as e:
            _log(f"public {api.split('/')[2]}: {e}")
            continue
        items = _deep_items(j, [])
        good = [i for i in items
                if i["download_url"].startswith("http")
                and "terabox.com/sharing" not in i["download_url"]]
        if good:
            # duplicate hatao
            seen, uniq = set(), []
            for i in good:
                if i["download_url"] in seen:
                    continue
                seen.add(i["download_url"])
                uniq.append(i)
            _log(f"public {api.split('/')[2]}: OK {len(uniq)} file")
            return uniq
        _log(f"public {api.split('/')[2]}: link nahi mila")
    raise Exception("kisi public API se link nahi mila")


# ---------- Rasta 2: cookie + sign ----------
def _find_js_token(html):
    for pat in (r'fn%28%22(.*?)%22%29', r'fn\("(.*?)"\)',
                r'"jsToken"\s*:\s*"(.*?)"', r'jsToken%22%3A%22(.*?)%22'):
        m = re.search(pat, html)
        if m and m.group(1):
            return m.group(1)
    return None


def _find_logid(html):
    m = re.search(r'dp-logid=([^&"\'\s]+)', html)
    return m.group(1) if m else ""


def _base(token, logid):
    return {"app_id": "250528", "web": "1", "channel": "dubox",
            "clienttype": "0", "jsToken": token, "dp-logid": logid}


async def _tokens(c, surl, cookie, host):
    for u in (f"{host}/sharing/link?surl={surl}", f"{host}/s/1{surl}"):
        try:
            r = await c.get(u, headers=_headers(cookie, host))
        except Exception:
            continue
        t = _find_js_token(r.text)
        if t:
            return t, _find_logid(r.text)
    raise Exception("jsToken nahi mila")


async def _meta(c, surl, cookie, host, token, logid):
    p = _base(token, logid)
    p.update({"shorturl": f"1{surl}", "root": "1"})
    j = _json(await c.get(f"{host}/api/shorturlinfo", params=p,
                          headers=_headers(cookie, host,
                                           f"{host}/sharing/link?surl={surl}")),
              "shorturlinfo")
    if j.get("errno") != 0:
        raise Exception(f"shorturlinfo errno={j.get('errno')}")
    return j.get("shareid"), j.get("uk"), [
        f for f in (j.get("list") or []) if str(f.get("isdir")) != "1"
    ]


async def _sign(c, surl, cookie, host, token, logid):
    """jsToken ke saath tplconfig -> sign + timestamp."""
    p = _base(token, logid)
    p.update({"surl": f"1{surl}", "fields": '["sign","timestamp"]'})
    j = _json(await c.get(f"{host}/share/tplconfig", params=p,
                          headers=_headers(cookie, host,
                                           f"{host}/sharing/link?surl={surl}")),
              "tplconfig")
    d = j.get("data") or {}
    if not d.get("sign"):
        raise Exception(f"tplconfig errno={j.get('errno')} sign nahi")
    return d["sign"], d.get("timestamp")


async def _dlink(c, surl, cookie, host, token, logid, sign, ts,
                 shareid, uk, fs_id):
    p = _base(token, logid)
    p.update({
        "sign": sign, "timestamp": str(ts),
        "shareid": str(shareid), "uk": str(uk), "primaryid": str(shareid),
        "product": "share", "nozip": "0", "type": "dlink",
        "fid_list": json.dumps([int(fs_id)]),
    })
    ref = f"{host}/sharing/link?surl={surl}"
    last = ""
    for path in ("/share/download", "/api/sharedownload"):
        try:
            j = _json(await c.get(f"{host}{path}", params=p,
                                  headers=_headers(cookie, host, ref)), path)
        except Exception as e:
            last = str(e)
            continue
        if j.get("errno") != 0:
            last = f"{path} errno={j.get('errno')}"
            continue
        dl = j.get("dlink") or (j.get("list") or [{}])[0].get("dlink")
        if dl:
            return dl
        last = f"{path}: dlink khali"
    raise Exception(last or "dlink nahi mila")


async def _via_cookie(c, surl, cookie, host):
    token, logid = await _tokens(c, surl, cookie, host)
    shareid, uk, files = await _meta(c, surl, cookie, host, token, logid)
    if not files:
        raise Exception("koi file nahi")
    sign, ts = await _sign(c, surl, cookie, host, token, logid)

    out = []
    for f in files:
        thumbs = f.get("thumbs") or {}
        dl = f.get("dlink") or ""
        if not dl:
            try:
                dl = await _dlink(c, surl, cookie, host, token, logid,
                                  sign, ts, shareid, uk, f.get("fs_id"))
            except Exception as e:
                _log(f"{host} dlink: {e}")
        if dl:
            out.append({
                "name": f.get("server_filename", "file"),
                "size": int(f.get("size", 0) or 0),
                "download_url": dl,
                "thumb": thumbs.get("url3") or thumbs.get("url2"),
            })
    if not out:
        raise Exception("sabhi files ka dlink khali")
    return out


# ---------- Main ----------
async def get_files(url, cookie):
    DEBUG.clear()
    async with httpx.AsyncClient(follow_redirects=True, timeout=45) as c:
        final_url = url
        try:
            final_url = str((await c.get(url, headers={"User-Agent": UA})).url)
        except Exception:
            pass

        # 1) Public API (sabse pehle, cookie ki zarurat nahi)
        try:
            return await _via_public(c, final_url)
        except Exception as e:
            _log(f"public: {e}")

        # 2) Cookie + sign flow
        surl = _surl(final_url) or _surl(url)
        if surl and cookie:
            for host in API_HOSTS:
                try:
                    return await _via_cookie(c, surl, cookie, host)
                except Exception as e:
                    _log(f"{host}: {e}")
        elif not cookie:
            _log("TERABOX_COOKIE khali hai")

        print("TeraBox debug:\n" + "\n".join(DEBUG), flush=True)
        raise Exception("Download link nahi mila. Logs me TeraBox debug dekho.")


async def download(url, cookie, path, progress=None):
    """Pehle bina cookie try, 403 aaye to cookie ke saath."""
    if not url or not str(url).startswith("http"):
        raise Exception("Download link khali hai.")

    base = {"User-Agent": UA, "Accept": "*/*",
            "Referer": "https://www.terabox.com/",
            "Connection": "keep-alive"}
    attempts = [base, {**base, "Cookie": cookie}] if cookie else [base]

    last = ""
    for h in attempts:
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=None,
                                         headers=h) as c:
                async with c.stream("GET", url) as r:
                    if r.status_code in (401, 403):
                        last = f"HTTP {r.status_code} (link block)"
                        continue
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
        except Exception as e:
            last = str(e)
    raise Exception(f"Download fail: {last}")

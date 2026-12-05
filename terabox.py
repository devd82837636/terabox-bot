import re
import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

TERABOX_RE = re.compile(
    r"https?://(?:www\.)?(?:terabox|1024terabox|teraboxapp|nephobox|4funbox|"
    r"mirrobox|momerybox|tibibox|freeterabox|1024tera|teraboxlink|terasharelink|"
    r"teraboxshare)\.[a-z]+/\S+",
    re.IGNORECASE,
)


def find_link(text):
    m = TERABOX_RE.search(text or "")
    return m.group(0) if m else None


def _surl(url):
    m = re.search(r"surl=([\w-]+)", url)
    if m:
        return m.group(1)
    m = re.search(r"/s/1([\w-]+)", url)
    return m.group(1) if m else None


async def get_files(url, cookie):
    """
    Return: list of {name, size, download_url, thumb}
    Raise Exception agar kuch na mile.
    """
    headers = {"User-Agent": UA, "Cookie": cookie}
    async with httpx.AsyncClient(follow_redirects=True, timeout=40,
                                 headers=headers) as c:
        r = await c.get(url)
        surl = _surl(str(r.url)) or _surl(url)
        if not surl:
            raise Exception("Link se surl nahi mila.")

        api = (
            "https://www.terabox.com/api/shorturlinfo"
            f"?app_id=250528&web=1&channel=dubox&clienttype=0&root=1&shorturl=1{surl}"
        )
        j = (await c.get(api)).json()
        if j.get("errno") != 0 or not j.get("list"):
            raise Exception(
                f"TeraBox API error (errno={j.get('errno')}). "
                "Cookie expire ho sakta hai."
            )

        files = []
        for f in j["list"]:
            if str(f.get("isdir")) == "1":
                continue
            dlink = f.get("dlink")
            real = await _resolve_dlink(c, dlink) if dlink else None
            thumbs = f.get("thumbs") or {}
            files.append({
                "name": f.get("server_filename", "file"),
                "size": int(f.get("size", 0)),
                "download_url": real or dlink,
                "thumb": thumbs.get("url3") or thumbs.get("url2"),
            })
        if not files:
            raise Exception("Koi downloadable file nahi mili.")
        return files


async def _resolve_dlink(client, dlink):
    try:
        r = await client.head(dlink, follow_redirects=False)
        return r.headers.get("location") or dlink
    except Exception:
        return dlink


async def download(url, cookie, path, progress=None):
    """File ko disk pe stream karo. progress(done, total) optional."""
    headers = {"User-Agent": UA, "Cookie": cookie}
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

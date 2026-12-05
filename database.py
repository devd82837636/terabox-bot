import time
from datetime import datetime, timedelta, timezone

from motor.motor_asyncio import AsyncIOMotorClient

import config

_client = None
users = None
cache = None


async def init_db():
    global _client, users, cache
    _client = AsyncIOMotorClient(config.MONGO_URI)
    db = _client[config.DB_NAME]
    users = db["users"]
    cache = db["cache"]
    await users.create_index("user_id", unique=True)
    await cache.create_index("url_key", unique=True)
    print("✅ MongoDB connected")


def _today():
    tz = timezone(timedelta(minutes=config.TZ_OFFSET_MIN))
    return datetime.now(tz).strftime("%Y-%m-%d")


async def add_user(user_id):
    await users.update_one(
        {"user_id": user_id},
        {"$setOnInsert": {
            "user_id": user_id,
            "joined_at": int(time.time()),
            "is_premium": False,
            "premium_until": 0,
            "total_dl": 0,
            "day_key": "",
            "day_count": 0,
        }},
        upsert=True,
    )


async def get_user(user_id):
    return await users.find_one({"user_id": user_id})


async def is_premium(user_id):
    u = await get_user(user_id)
    if not u:
        return False
    return bool(u.get("is_premium")) and u.get("premium_until", 0) > int(time.time())


async def remaining(user_id, free_limit):
    if await is_premium(user_id):
        return None
    u = await get_user(user_id)
    used = u.get("day_count", 0) if u and u.get("day_key") == _today() else 0
    return max(0, free_limit - used)


async def consume(user_id):
    u = await get_user(user_id)
    today = _today()
    day_count = (u.get("day_count", 0) + 1) if (u and u.get("day_key") == today) else 1
    await users.update_one(
        {"user_id": user_id},
        {"$inc": {"total_dl": 1}, "$set": {"day_key": today, "day_count": day_count}},
    )


async def set_premium(user_id, days):
    now = int(time.time())
    u = await get_user(user_id)
    base = now
    if u and u.get("is_premium") and u.get("premium_until", 0) > now:
        base = u["premium_until"]
    until = base + days * 86400
    await users.update_one(
        {"user_id": user_id},
        {
            "$set": {"is_premium": True, "premium_until": until},
            "$setOnInsert": {
                "user_id": user_id,
                "joined_at": now,
                "total_dl": 0,
                "day_key": "",
                "day_count": 0,
            },
        },
        upsert=True,
    )
    return until


async def remove_premium(user_id):
    await users.update_one(
        {"user_id": user_id},
        {"$set": {"is_premium": False, "premium_until": 0}},
    )


async def premium_users():
    out = []
    async for u in users.find(
        {"is_premium": True, "premium_until": {"$gt": int(time.time())}}
    ):
        out.append((u["user_id"], u.get("premium_until", 0)))
    return out


async def get_cache(url_key):
    return await cache.find_one({"url_key": url_key})


async def set_cache(url_key, file_id, file_type):
    await cache.update_one(
        {"url_key": url_key},
        {"$set": {"file_id": file_id, "file_type": file_type}},
        upsert=True,
    )


async def delete_cache(url_key):
    try:
        await cache.delete_one({"url_key": url_key})
    except Exception as e:
        print(f"cache delete fail: {e}", flush=True)


async def all_user_ids():
    ids = []
    async for doc in users.find({}, {"user_id": 1}):
        ids.append(doc["user_id"])
    return ids


async def stats():
    total = await users.count_documents({})
    prem = await users.count_documents(
        {"is_premium": True, "premium_until": {"$gt": int(time.time())}}
    )
    agg = await users.aggregate(
        [{"$group": {"_id": None, "s": {"$sum": "$total_dl"}}}]
    ).to_list(1)
    dls = agg[0]["s"] if agg else 0
    return total, prem, dls

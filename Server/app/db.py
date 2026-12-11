"""
MongoDB database connector and asynchronous/thread-safe helpers for EUR/USD collections:
- eurusd_candles (symbol, interval, datetime, o, h, l, c)
- eurusd_signals (full signal records + status + timestamps)
- eurusd_stats   (daily performance summaries)
- eurusd_state   (credit counter, last signal per strategy, daily trade count)
- eurusd_telegram_subscribers (separate from BTC subscribers)
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ASCENDING, DESCENDING, UpdateOne

from app.config import config

log = logging.getLogger("db")


class Database:
    client: Optional[AsyncIOMotorClient] = None
    db = None


db_manager = Database()


async def ensure_eurusd_collections_and_indexes(db=None) -> Dict[str, Any]:
    """Idempotently create EURUSD collections and indexes."""
    target_db = db if db is not None else db_manager.db
    if target_db is None:
        return {"ok": False, "reason": "MongoDB not connected"}

    existing_cols = set(await target_db.list_collection_names())
    cols = [
        config.mongodb_candles_collection,
        config.mongodb_signals_collection,
        config.mongodb_stats_collection,
        config.mongodb_state_collection,
        config.mongodb_subscribers_collection,
    ]
    created: List[str] = []
    for col_name in cols:
        if col_name and col_name not in existing_cols:
            try:
                await target_db.create_collection(col_name)
                created.append(col_name)
            except Exception:
                pass

    # eurusd_candles indexes
    candles_col = target_db[config.mongodb_candles_collection]
    await candles_col.create_index(
        [("symbol", ASCENDING), ("interval", ASCENDING), ("datetime", ASCENDING)],
        unique=True,
        name="uniq_symbol_interval_datetime",
    )
    await candles_col.create_index(
        [("datetime", DESCENDING)],
        name="idx_candles_datetime",
    )
    await candles_col.create_index(
        [("interval", ASCENDING), ("time", ASCENDING)],
        name="idx_candles_interval_time",
    )

    # eurusd_signals indexes
    sig_col = target_db[config.mongodb_signals_collection]
    await sig_col.create_index("id", unique=True, name="uniq_signal_id")
    await sig_col.create_index([("created_at", DESCENDING)], name="idx_signals_datetime")
    await sig_col.create_index([("created_ts", DESCENDING)], name="idx_signals_created_ts")
    await sig_col.create_index("status", name="idx_signals_status")
    await sig_col.create_index("strategy", name="idx_signals_strategy")

    # eurusd_stats indexes
    stats_col = target_db[config.mongodb_stats_collection]
    await stats_col.create_index("date", unique=True, name="uniq_stats_date")
    await stats_col.create_index([("datetime", DESCENDING)], name="idx_stats_datetime")

    # eurusd_state indexes
    state_col = target_db[config.mongodb_state_collection]
    await state_col.create_index("key", unique=True, name="uniq_state_key")

    # eurusd_telegram_subscribers indexes
    sub_col = target_db[config.mongodb_subscribers_collection]
    await sub_col.create_index("chat_id", unique=True, name="uniq_subscriber_chat_id")

    return {"ok": True, "collections": cols, "created": created}


async def connect_mongo():
    clean_uri = config.mongodb_uri.strip().strip('"').strip("'")
    if "MONGO_URI=" in clean_uri:
        clean_uri = clean_uri.split("MONGO_URI=")[-1]

    masked_uri = clean_uri
    if "@" in clean_uri and "://" in clean_uri:
        prefix, rest = clean_uri.split("://", 1)
        if "@" in rest:
            credentials, host_part = rest.split("@", 1)
            if ":" in credentials:
                user = credentials.split(":", 1)[0]
                masked_uri = f"{prefix}://{user}:****@{host_part}"

    log.info("Attempting to connect to MongoDB at %s...", masked_uri)
    try:
        db_manager.client = AsyncIOMotorClient(clean_uri, serverSelectionTimeoutMS=5000)
        db_manager.db = db_manager.client[config.mongodb_db_name]
        await db_manager.client.admin.command("ping")
        await ensure_eurusd_collections_and_indexes(db_manager.db)
        log.info(
            "Connected to MongoDB (DB: %s, collections: candles=%s, signals=%s, stats=%s, state=%s, subscribers=%s)",
            config.mongodb_db_name,
            config.mongodb_candles_collection,
            config.mongodb_signals_collection,
            config.mongodb_stats_collection,
            config.mongodb_state_collection,
            config.mongodb_subscribers_collection,
        )
    except Exception as e:
        db_manager.db = None
        log.warning("Could not connect to MongoDB (running with local cache fallback): %s", e)


async def close_mongo():
    if db_manager.client:
        db_manager.client.close()
        db_manager.client = None
        db_manager.db = None
        log.info("Closed MongoDB connection.")


# --- Candles ---

async def save_candles_to_db(symbol: str, interval: str, rows: List[Dict[str, Any]]) -> int:
    if db_manager.db is None or not rows:
        return 0
    try:
        ops = []
        for r in rows:
            dt_str = str(r.get("datetime") or "")
            if not dt_str:
                continue
            doc = {
                "symbol": symbol,
                "interval": interval,
                "datetime": dt_str,
                "time": int(r["time"]),
                "o": float(r["open"]),
                "h": float(r["high"]),
                "l": float(r["low"]),
                "c": float(r["close"]),
                "v": float(r.get("volume", 0.0)),
            }
            ops.append(
                UpdateOne(
                    {"symbol": symbol, "interval": interval, "datetime": dt_str},
                    {"$set": doc},
                    upsert=True,
                )
            )
        if not ops:
            return 0
        res = await db_manager.db[config.mongodb_candles_collection].bulk_write(ops, ordered=False)
        return int(res.upserted_count + res.modified_count)
    except Exception as e:
        log.error("Failed to save candles to MongoDB: %s", e)
        return 0


async def get_candles_from_db(symbol: str, interval: str, limit: int = 300) -> List[Dict[str, Any]]:
    if db_manager.db is None:
        return []
    try:
        cursor = (
            db_manager.db[config.mongodb_candles_collection]
            .find({"symbol": symbol, "interval": interval}, {"_id": 0})
            .sort("time", -1)
            .limit(limit)
        )
        docs = await cursor.to_list(length=limit)
        docs.reverse()
        return [
            {
                "symbol": d.get("symbol", symbol),
                "interval": d.get("interval", interval),
                "datetime": d.get("datetime"),
                "time": int(d.get("time", 0)),
                "open": float(d.get("o", 0.0)),
                "high": float(d.get("h", 0.0)),
                "low": float(d.get("l", 0.0)),
                "close": float(d.get("c", 0.0)),
                "volume": float(d.get("v", 0.0)),
            }
            for d in docs
        ]
    except Exception as e:
        log.error("Failed to fetch candles from MongoDB: %s", e)
        return []


# --- Signals ---

async def save_signal_to_db(signal_doc: Dict[str, Any]):
    if db_manager.db is not None:
        try:
            doc = dict(signal_doc)
            await db_manager.db[config.mongodb_signals_collection].update_one(
                {"id": doc["id"]},
                {"$set": doc},
                upsert=True,
            )
        except Exception as e:
            log.error("Failed to save signal to MongoDB: %s", e)


async def get_signals_from_db(
    limit: int = 200,
    skip: int = 0,
    status: Optional[str] = None,
    strategy: Optional[str] = None,
) -> List[Dict[str, Any]]:
    if db_manager.db is not None:
        try:
            query: Dict[str, Any] = {}
            if status:
                query["status"] = status
            if strategy:
                query["strategy"] = strategy
            cursor = (
                db_manager.db[config.mongodb_signals_collection]
                .find(query, {"_id": 0})
                .sort("created_ts", -1)
                .skip(max(0, skip))
                .limit(limit)
            )
            return await cursor.to_list(length=limit)
        except Exception as e:
            log.error("Failed to fetch signals from MongoDB: %s", e)
    return []


# --- Daily Stats ---

async def save_daily_stat_to_db(stat_doc: Dict[str, Any]):
    if db_manager.db is not None and stat_doc.get("date"):
        try:
            await db_manager.db[config.mongodb_stats_collection].update_one(
                {"date": stat_doc["date"]},
                {"$set": dict(stat_doc)},
                upsert=True,
            )
        except Exception as e:
            log.error("Failed to save daily stats to MongoDB: %s", e)


async def get_daily_stats_from_db(limit: int = 30) -> List[Dict[str, Any]]:
    if db_manager.db is not None:
        try:
            cursor = (
                db_manager.db[config.mongodb_stats_collection]
                .find({}, {"_id": 0})
                .sort("date", -1)
                .limit(limit)
            )
            return await cursor.to_list(length=limit)
        except Exception as e:
            log.error("Failed to fetch daily stats from MongoDB: %s", e)
    return []


# --- State ---

async def save_state_to_db(key: str, data: Dict[str, Any]):
    if db_manager.db is not None:
        try:
            doc = dict(data)
            doc["key"] = key
            await db_manager.db[config.mongodb_state_collection].update_one(
                {"key": key},
                {"$set": doc},
                upsert=True,
            )
        except Exception as e:
            log.error("Failed to save state (%s) to MongoDB: %s", key, e)


async def get_state_from_db(key: str) -> Optional[Dict[str, Any]]:
    if db_manager.db is not None:
        try:
            return await db_manager.db[config.mongodb_state_collection].find_one({"key": key}, {"_id": 0})
        except Exception as e:
            log.error("Failed to load state (%s) from MongoDB: %s", key, e)
    return None


# --- Telegram Subscribers ---

async def upsert_telegram_subscriber(chat_id: str, meta: Optional[Dict[str, Any]] = None):
    if db_manager.db is not None:
        try:
            doc: Dict[str, Any] = {"chat_id": str(chat_id), "active": True}
            if meta:
                for k in ("chat_type", "username", "first_name", "last_name", "title", "subscribed_ts"):
                    if meta.get(k) is not None:
                        doc[k] = meta[k]
            await db_manager.db[config.mongodb_subscribers_collection].update_one(
                {"chat_id": str(chat_id)},
                {"$set": doc},
                upsert=True,
            )
        except Exception as e:
            log.error("Failed to save Telegram subscriber to MongoDB: %s", e)


async def remove_telegram_subscriber(chat_id: str):
    if db_manager.db is not None:
        try:
            await db_manager.db[config.mongodb_subscribers_collection].update_one(
                {"chat_id": str(chat_id)},
                {"$set": {"active": False}},
            )
        except Exception as e:
            log.error("Failed to deactivate Telegram subscriber in MongoDB: %s", e)


async def get_telegram_subscribers() -> List[Dict[str, Any]]:
    if db_manager.db is not None:
        try:
            cursor = db_manager.db[config.mongodb_subscribers_collection].find(
                {"active": {"$ne": False}},
                {"_id": 0},
            )
            return await cursor.to_list(length=500)
        except Exception as e:
            log.error("Failed to fetch Telegram subscribers from MongoDB: %s", e)
    return []

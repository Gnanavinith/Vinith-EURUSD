"""
Idempotent database migration / initialization script for EUR/USD collections & indexes.
Run from Server/:
    python -m app.init_db
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from app.config import config
from app.db import close_mongo, connect_mongo, db_manager, ensure_eurusd_collections_and_indexes

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("init_db")


def ensure_local_storage() -> None:
    Path(config.candle_cache_dir).mkdir(parents=True, exist_ok=True)
    Path(config.signals_log_file).parent.mkdir(parents=True, exist_ok=True)
    Path(config.state_file).parent.mkdir(parents=True, exist_ok=True)
    if not Path(config.signals_log_file).exists():
        Path(config.signals_log_file).write_text("[]", encoding="utf-8")
    if not Path(config.state_file).exists():
        Path(config.state_file).write_text("{}", encoding="utf-8")


async def run_init() -> dict:
    ensure_local_storage()
    await connect_mongo()
    if db_manager.db is None:
        log.warning("MongoDB unavailable; local JSON/CSV storage initialized only.")
        return {"ok": True, "mode": "local_only"}

    res = await ensure_eurusd_collections_and_indexes(db_manager.db)
    await db_manager.db[config.mongodb_state_collection].update_one(
        {"key": "migration_meta"},
        {"$set": {"key": "migration_meta", "schema_version": 1, "symbol": config.instrument.symbol}},
        upsert=True,
    )
    await close_mongo()
    return {"ok": True, "mode": "mongodb", **res}


if __name__ == "__main__":
    outcome = asyncio.run(run_init())
    print(json.dumps(outcome, indent=2))

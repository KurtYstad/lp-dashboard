#!/usr/bin/env python3

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Request
from dotenv import dotenv_values
from hexbytes import HexBytes
from starlette.concurrency import run_in_threadpool

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from monitor.monitor import (  # noqa: E402
    HANDLERS,
    POOL_FILE,
    TELEGRAM_CONF,
    Pool,
    ProtocolHandler,
    load_pools,
    notify_trade,
    pool_key,
)
from pricing import RPC_URLS, get_web3_instance, normalize_chain  # noqa: E402

logger = logging.getLogger("pool-webhook")
MAX_REQUEST_BODY_BYTES = 5 * 1024 * 1024
DEFAULT_STATE_FILE = Path.home() / ".local" / "state" / "lp-dashboard" / "webhook.sqlite3"
LOG_PROCESSING_LOCK = threading.Lock()


def parse_signing_keys(value: str | None) -> list[str]:
    if not value:
        return []
    return list(
        dict.fromkeys(
            key
            for raw_key in value.split(",")
            if (key := raw_key.strip()) and not key.startswith("replace_with_")
        )
    )


def load_signing_keys() -> tuple[str, ...]:
    values = [
        os.getenv("ALCHEMY_WEBHOOK_SIGNING_KEYS"),
        os.getenv("ALCHEMY_WEBHOOK_SIGNING_KEY"),
    ]
    for env_file in (PROJECT_DIR / ".env", Path(__file__).with_name(".env")):
        env_values = dotenv_values(env_file)
        values.extend(
            (
                env_values.get("ALCHEMY_WEBHOOK_SIGNING_KEYS"),
                env_values.get("ALCHEMY_WEBHOOK_SIGNING_KEY"),
            )
        )

    return tuple(dict.fromkeys(key for value in values for key in parse_signing_keys(value)))


@dataclass
class ChainContext:
    handlers: dict[str, ProtocolHandler]
    pools_by_key: dict[str, Pool]


def verify_signature(body: bytes, signature: str, signing_keys: tuple[str, ...]) -> bool:
    if not signature.isascii():
        return False
    valid = False
    for signing_key in signing_keys:
        expected = hmac.new(
            signing_key.encode("utf-8"),
            body,
            hashlib.sha256,
        ).hexdigest()
        valid = hmac.compare_digest(expected, signature.lower()) or valid
    return valid


def parse_integer(value: Any, field_name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 16 if value.lower().startswith("0x") else 10)
        except ValueError as error:
            raise ValueError(f"{field_name} must be an integer") from error
    raise ValueError(f"{field_name} must be an integer")


def alchemy_log_to_web3(log: Any, block_number: Any) -> dict[str, Any]:
    if not isinstance(log, dict):
        raise ValueError("Each log must be an object")

    try:
        address = log["account"]["address"]
        topics = log["topics"]
        data = log["data"]
        transaction_hash = log["transaction"]["hash"]
        log_index = log["index"]
    except (KeyError, TypeError) as error:
        raise ValueError("Log is missing a required GraphQL field") from error

    if not isinstance(address, str) or not isinstance(topics, list):
        raise ValueError("Log has invalid address or topics")
    if not isinstance(data, str) or not isinstance(transaction_hash, str):
        raise ValueError("Log has invalid data or transaction hash")
    if not all(isinstance(topic, str) for topic in topics):
        raise ValueError("Log topics must be hexadecimal strings")

    try:
        return {
            "address": address,
            "topics": [HexBytes(topic) for topic in topics],
            "data": HexBytes(data),
            "transactionHash": HexBytes(transaction_hash),
            "logIndex": parse_integer(log_index, "log index"),
            "blockNumber": parse_integer(block_number, "block number"),
        }
    except (TypeError, ValueError) as error:
        raise ValueError("Log contains invalid hexadecimal data or indices") from error


def build_chain_context(chain: str, pools: list[Pool]) -> ChainContext:
    rpc_url = os.getenv(f"RPC_URL_{chain.upper()}") or RPC_URLS.get(chain)
    if not rpc_url:
        raise ValueError(
            f"No RPC endpoint for {chain}; configure ALCHEMY_API_KEY or RPC_URL_{chain.upper()}"
        )
    w3 = get_web3_instance(chain, rpc_url)

    grouped: dict[str, list[Pool]] = {}
    for pool in pools:
        grouped.setdefault(pool.protocol, []).append(pool)

    handlers: dict[str, ProtocolHandler] = {}
    active_pools: list[Pool] = []
    for protocol, protocol_pools in grouped.items():
        handler_type = HANDLERS.get(protocol)
        if handler_type is None:
            raise ValueError(f"Unsupported protocol {protocol!r}")
        handler = handler_type()
        prepared_pools = handler.prepare(w3, protocol_pools)
        if prepared_pools:
            handlers[protocol] = handler
            active_pools.extend(prepared_pools)

    if not handlers:
        raise RuntimeError(f"No valid pools configured on {chain}")
    return ChainContext(
        handlers=handlers,
        pools_by_key={pool_key(pool): pool for pool in active_pools},
    )


def initialize_state_database(path: Path) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS processed_logs (
                chain TEXT NOT NULL,
                transaction_hash TEXT NOT NULL,
                log_index INTEGER NOT NULL,
                processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (chain, transaction_hash, log_index)
            )
            """
        )


def process_logs(
    chain: str,
    context: ChainContext,
    logs: list[dict[str, Any]],
    state_file: Path,
) -> int:
    processed_count = 0
    with LOG_PROCESSING_LOCK:
        for log in logs:
            pool = None
            for candidate_handler in context.handlers.values():
                pool = candidate_handler.pool_for_log(log, context.pools_by_key)
                if pool is not None:
                    break
            if pool is None:
                continue

            handler = context.handlers[pool.protocol]
            transaction_hash = log["transactionHash"].hex().lower()
            log_index = log["logIndex"]
            with sqlite3.connect(state_file, timeout=30) as connection:
                already_processed = connection.execute(
                    """
                    SELECT 1 FROM processed_logs
                    WHERE chain = ? AND transaction_hash = ? AND log_index = ?
                    """,
                    (chain, transaction_hash, log_index),
                ).fetchone()
                if already_processed:
                    continue

                trade = handler.decode_trade(log, pool)
                if trade is not None:
                    notify_trade(pool, trade, log)

                connection.execute(
                    """
                    INSERT INTO processed_logs (chain, transaction_hash, log_index)
                    VALUES (?, ?, ?)
                    """,
                    (chain, transaction_hash, log_index),
                )
            processed_count += 1
    return processed_count


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    signing_keys = load_signing_keys()
    if not signing_keys:
        raise RuntimeError("No Alchemy webhook signing key is configured")
    if not TELEGRAM_CONF.is_file():
        raise FileNotFoundError(f"Telegram config not found: {TELEGRAM_CONF}")

    pools_by_chain: dict[str, list[Pool]] = {}
    for pool in load_pools(POOL_FILE):
        pools_by_chain.setdefault(pool.chain, []).append(pool)

    state_file = Path(os.getenv("WEBHOOK_STATE_FILE", str(DEFAULT_STATE_FILE))).expanduser()
    initialize_state_database(state_file)

    app.state.signing_keys = signing_keys
    app.state.pools_by_chain = pools_by_chain
    app.state.chain_contexts = {}
    app.state.chain_context_lock = threading.Lock()
    app.state.state_file = state_file
    yield


app = FastAPI(
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


async def read_request_body(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_REQUEST_BODY_BYTES:
                raise HTTPException(status_code=413, detail="Webhook payload is too large")
        except ValueError as error:
            raise HTTPException(status_code=400, detail="Invalid Content-Length") from error

    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_REQUEST_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Webhook payload is too large")
    return bytes(body)


def get_chain_context(request: Request, chain: str) -> ChainContext:
    contexts: dict[str, ChainContext] = request.app.state.chain_contexts
    context = contexts.get(chain)
    if context is not None:
        return context

    with request.app.state.chain_context_lock:
        context = contexts.get(chain)
        if context is None:
            context = build_chain_context(
                chain,
                request.app.state.pools_by_chain[chain],
            )
            contexts[chain] = context
    return context


@app.post("/alchemy/{chain}")
async def receive_alchemy_webhook(chain: str, request: Request) -> dict[str, Any]:
    signature = request.headers.get("x-alchemy-signature")
    if not signature:
        raise HTTPException(status_code=401, detail="Invalid Alchemy signature")

    body = await read_request_body(request)
    if not verify_signature(body, signature, request.app.state.signing_keys):
        raise HTTPException(status_code=401, detail="Invalid Alchemy signature")

    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from error

    try:
        canonical_chain = normalize_chain(chain)
    except ValueError as error:
        raise HTTPException(status_code=404, detail="Unknown chain") from error
    if canonical_chain not in request.app.state.pools_by_chain:
        raise HTTPException(status_code=404, detail="No pools configured for this chain")

    try:
        block = payload["event"]["data"]["block"]
        raw_logs = block["logs"]
        if not isinstance(raw_logs, list):
            raise ValueError("Block logs must be a list")
        if raw_logs:
            block_number = block["number"]
            logs = [alchemy_log_to_web3(log, block_number) for log in raw_logs]
        else:
            logs = []
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Invalid Alchemy event payload") from error

    if not logs:
        return {"status": "accepted", "processed_logs": 0}

    try:
        context = await run_in_threadpool(get_chain_context, request, canonical_chain)
        processed_count = await run_in_threadpool(
            process_logs,
            canonical_chain,
            context,
            logs,
            request.app.state.state_file,
        )
    except Exception as error:
        logger.exception("Could not process Alchemy webhook for %s", canonical_chain)
        raise HTTPException(
            status_code=503,
            detail="Webhook processing failed; retry delivery",
        ) from error

    logger.info(
        "Accepted Alchemy webhook %s for %s; processed %d log(s)",
        payload.get("id", "unknown"),
        canonical_chain,
        processed_count,
    )
    return {"status": "accepted", "processed_logs": processed_count}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("monitor.webhook:app", host="127.0.0.1", port=8001)

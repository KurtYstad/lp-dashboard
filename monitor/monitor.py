#!/usr/bin/env python3

from __future__ import annotations

import asyncio
import html
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from eth_abi import decode
import httpx
from web3 import Web3

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

load_dotenv(Path(__file__).with_name(".env"))

from pricing import (  # noqa: E402
    DEXSCREENER_CHAIN_IDS,
    RPC_URLS,
    get_token_usd_price,
    get_web3_instance,
    normalize_chain,
)

import telegram_send  # noqa: E402

POOL_FILE = Path(__file__).with_name("pools")
TELEGRAM_CONF = Path(os.getenv("TELEGRAM_CONF", "telegram.conf"))
if not TELEGRAM_CONF.is_absolute():
    TELEGRAM_CONF = Path(__file__).parent / TELEGRAM_CONF
POLL_INTERVAL = 60
MAX_BLOCK_RANGE = 10
V4_POOL_MANAGER = "0x000000000004444c5dc75cB358380D2e3dE08A90"
WRAPPED_NATIVE = {
    "eth": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
    "arbitrum": "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1",
    "base": "0x4200000000000000000000000000000000000006",
    "optimism": "0x4200000000000000000000000000000000000006",
    "polygon": "0x7ceB23fD6bC0adD59E62ac25578270cFf1b9f619",
}

V2_SWAP_TOPIC = Web3.to_hex(
    Web3.keccak(text="Swap(address,uint256,uint256,uint256,uint256,address)")
)
V3_SWAP_TOPIC = Web3.to_hex(
    Web3.keccak(text="Swap(address,address,int256,int256,uint160,uint128,int24)")
)
V4_SWAP_TOPIC = Web3.to_hex(
    Web3.keccak(text="Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")
)
logger = logging.getLogger("pool-monitor")


@dataclass(frozen=True)
class Pool:
    protocol: str
    chain: str
    version: str | None
    address: str


@dataclass(frozen=True)
class Token:
    address: str
    price_address: str
    symbol: str
    decimals: int


@dataclass(frozen=True)
class Trade:
    bought: Token
    bought_amount: Decimal
    paid: Token
    paid_amount: Decimal


def load_pools(path: Path = POOL_FILE) -> list[Pool]:
    pools = []
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split(":")]
        protocol = parts[0].lower()
        expected_parts = 4 if protocol == "uniswap" else 3
        if len(parts) != expected_parts:
            raise ValueError(
                f"{path}:{line_number}: expected {expected_parts} colon-separated fields"
            )
        _, chain, *pool_fields = parts
        version, address = (
            (pool_fields[0].lower(), pool_fields[1])
            if protocol == "uniswap"
            else (None, pool_fields[0])
        )
        chain_key = normalize_chain(chain)
        if protocol == "uniswap" and version not in {"v2", "v3", "v4"}:
            raise ValueError(f"{path}:{line_number}: unsupported Uniswap version {version!r}")
        if version == "v4":
            pool_id = address.removeprefix("0x")
            try:
                pool_id_bytes = bytes.fromhex(pool_id)
            except ValueError as error:
                raise ValueError(f"{path}:{line_number}: V4 pool ID must be hexadecimal") from error
            if not address.lower().startswith("0x") or len(pool_id_bytes) != 32:
                raise ValueError(f"{path}:{line_number}: V4 pool ID must be 32 bytes")
            address = "0x" + pool_id.lower()
        else:
            if not Web3.is_address(address):
                raise ValueError(f"{path}:{line_number}: invalid pool address {address!r}")
            address = Web3.to_checksum_address(address)
        pools.append(Pool(protocol, chain_key, version, address))
    if not pools:
        raise ValueError(f"No pools configured in {path}")
    return pools


def token_details(w3: Web3, chain: str, address: str) -> Token:
    price_address = address
    if address.lower() == "0x0000000000000000000000000000000000000000":
        try:
            price_address = WRAPPED_NATIVE[chain]
        except KeyError as error:
            raise ValueError(f"No wrapped-native token configured for {chain}") from error

    contract = w3.eth.contract(
        address=Web3.to_checksum_address(price_address),
        abi=[
            {
                "inputs": [],
                "name": "symbol",
                "outputs": [{"type": "string"}],
                "stateMutability": "view",
                "type": "function",
            },
            {
                "inputs": [],
                "name": "decimals",
                "outputs": [{"type": "uint8"}],
                "stateMutability": "view",
                "type": "function",
            },
        ],
    )
    try:
        symbol = contract.functions.symbol().call()
    except Exception as error:
        logger.warning("Could not read token symbol for %s: %s", address, error)
        symbol = price_address[:8] + "..."
    decimals = contract.functions.decimals().call()
    return Token(address, price_address, str(symbol), int(decimals))


class ProtocolHandler:
    """Protocol-specific log discovery and decoding interface."""

    def prepare(self, w3: Web3, pools: list[Pool]) -> list[Pool]:
        raise NotImplementedError

    def get_logs(
        self, w3: Web3, pools: list[Pool], from_block: int, to_block: int
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def decode_trade(self, log: dict[str, Any], pool: Pool) -> Trade | None:
        raise NotImplementedError

    def pool_for_log(self, log: dict[str, Any], pools_by_key: dict[str, Pool]) -> Pool | None:
        raise NotImplementedError


class UniswapHandler(ProtocolHandler):
    def __init__(self) -> None:
        self.tokens: dict[str, tuple[Token, Token]] = {}

    def prepare(self, w3: Web3, pools: list[Pool]) -> list[Pool]:
        active_pools = []
        for pool in pools:
            try:
                if pool.version == "v4":
                    token_addresses = self._v4_tokens(pool)
                else:
                    if not w3.eth.get_code(pool.address):
                        raise ValueError(
                            f"No contract code at {pool.address} on {pool.chain}"
                        )
                    contract = w3.eth.contract(
                        address=pool.address,
                        abi=[
                            {
                                "inputs": [],
                                "name": "token0",
                                "outputs": [{"type": "address"}],
                                "stateMutability": "view",
                                "type": "function",
                            },
                            {
                                "inputs": [],
                                "name": "token1",
                                "outputs": [{"type": "address"}],
                                "stateMutability": "view",
                                "type": "function",
                            },
                        ],
                    )
                    token_addresses = (
                        contract.functions.token0().call(),
                        contract.functions.token1().call(),
                    )
                self.tokens[pool_key(pool)] = (
                    token_details(w3, pool.chain, token_addresses[0]),
                    token_details(w3, pool.chain, token_addresses[1]),
                )
                active_pools.append(pool)
            except Exception:
                logger.exception(
                    "Skipping invalid %s pool %s on %s",
                    pool.version,
                    pool.address,
                    pool.chain,
                )
        return active_pools

    @staticmethod
    def _v4_tokens(pool: Pool) -> tuple[str, str]:
        chain_id = DEXSCREENER_CHAIN_IDS[pool.chain]
        response = httpx.get(
            f"https://api.dexscreener.com/latest/dex/pairs/{chain_id}/{pool.address}",
            timeout=10.0,
        )
        response.raise_for_status()
        pairs = response.json().get("pairs") or []
        pair = next(
            (
                item for item in pairs
                if item.get("pairAddress", "").lower() == pool.address.lower()
                and item.get("chainId") == chain_id
            ),
            None,
        )
        if not pair:
            raise RuntimeError(f"No indexed V4 pool found for {pool.address} on {pool.chain}")
        token0 = pair.get("baseToken", {}).get("address")
        token1 = pair.get("quoteToken", {}).get("address")
        if not Web3.is_address(token0) or not Web3.is_address(token1):
            raise RuntimeError(f"Invalid token addresses returned for V4 pool {pool.address}")
        return tuple(
            Web3.to_checksum_address(address)
            for address in sorted((token0, token1), key=lambda value: int(value, 16))
        )

    def get_logs(
        self, w3: Web3, pools: list[Pool], from_block: int, to_block: int
    ) -> list[dict[str, Any]]:
        logs = []
        for version in ("v2", "v3", "v4"):
            version_pools = [pool for pool in pools if pool.version == version]
            if not version_pools:
                continue
            if version == "v4":
                params = {
                    "address": Web3.to_checksum_address(V4_POOL_MANAGER),
                    "topics": [
                        V4_SWAP_TOPIC,
                        [pool.address for pool in version_pools],
                    ],
                    "fromBlock": from_block,
                    "toBlock": to_block,
                }
            else:
                params = {
                    "address": [pool.address for pool in version_pools],
                    "topics": [V2_SWAP_TOPIC if version == "v2" else V3_SWAP_TOPIC],
                    "fromBlock": from_block,
                    "toBlock": to_block,
                }
            logs.extend(w3.eth.get_logs(params))
        return logs

    def pool_for_log(self, log: dict[str, Any], pools_by_key: dict[str, Pool]) -> Pool | None:
        if log["address"].lower() == V4_POOL_MANAGER.lower():
            key = Web3.to_hex(log["topics"][1]).lower()
        else:
            key = log["address"].lower()
        return pools_by_key.get(key)

    def decode_trade(self, log: dict[str, Any], pool: Pool) -> Trade | None:
        token0, token1 = self.tokens[pool_key(pool)]
        if pool.version == "v2":
            amount0_in, amount1_in, amount0_out, amount1_out = decode(
                ("uint256", "uint256", "uint256", "uint256"), log["data"]
            )
            if amount0_out:
                bought, bought_raw, paid, paid_raw = token0, amount0_out, token1, amount1_in
            elif amount1_out:
                bought, bought_raw, paid, paid_raw = token1, amount1_out, token0, amount0_in
            else:
                return None
        else:
            amount0, amount1 = decode(("int256", "int256"), log["data"]) if pool.version == "v3" else decode(
                ("int128", "int128"), log["data"]
            )
            if amount0 < 0:
                bought, bought_raw, paid, paid_raw = token0, -amount0, token1, amount1
            elif amount1 < 0:
                bought, bought_raw, paid, paid_raw = token1, -amount1, token0, amount0
            else:
                return None
        if paid_raw <= 0:
            return None
        return Trade(
            bought,
            Decimal(bought_raw) / (Decimal(10) ** bought.decimals),
            paid,
            Decimal(paid_raw) / (Decimal(10) ** paid.decimals),
        )


HANDLERS: dict[str, type[ProtocolHandler]] = {"uniswap": UniswapHandler}


def pool_key(pool: Pool) -> str:
    return pool.address.lower()


def notify_trade(pool: Pool, trade: Trade, log: dict[str, Any]) -> None:
    usd_price = get_token_usd_price(trade.paid.price_address, pool.chain)
    usd_value = trade.paid_amount * usd_price
    message = (
        "<b>Uniswap Trade</b>\n"
        f"{html.escape(pool.chain)} · {html.escape(pool.version or '')}\n"
        f"Kauf: {trade.bought_amount:,.6g} {html.escape(trade.bought.symbol)}\n"
        f"Verkauf: {trade.paid_amount:,.6g} {html.escape(trade.paid.symbol)}\n"
        f"Gegenwert: ${usd_value:,.2f}\n"
        f"Pool: <code>{html.escape(pool.address)}</code>\n"
        f"Tx: <code>{html.escape(log['transactionHash'].hex())}</code>"
    )
    asyncio.run(
        telegram_send.send(
            conf=str(TELEGRAM_CONF),
            parse_mode="html",
            messages=[message],
        )
    )


def watch_chain(chain: str, pools: list[Pool]) -> None:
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
    active_grouped: dict[str, list[Pool]] = {}
    for protocol, protocol_pools in grouped.items():
        handler_type = HANDLERS.get(protocol)
        if handler_type is None:
            raise ValueError(f"Unsupported protocol {protocol!r}")
        handler = handler_type()
        active_pools = handler.prepare(w3, protocol_pools)
        if active_pools:
            handlers[protocol] = handler
            active_grouped[protocol] = active_pools

    if not handlers:
        raise RuntimeError(f"No valid pools configured on {chain}")
    grouped = active_grouped

    pools_by_key = {pool_key(pool): pool for protocol_pools in grouped.values() for pool in protocol_pools}
    active_pool_count = len(pools_by_key)
    last_block = w3.eth.block_number
    sent_events: dict[str, int] = {}
    logger.info(
        "Monitoring %d pool(s) on %s from block %d",
        active_pool_count,
        chain,
        last_block,
    )

    while True:
        try:
            head = w3.eth.block_number
            start = last_block + 1
            while start <= head:
                end = min(start + MAX_BLOCK_RANGE - 1, head)
                for protocol, handler in handlers.items():
                    for log in handler.get_logs(w3, grouped[protocol], start, end):
                        pool = handler.pool_for_log(log, pools_by_key)
                        if pool is None:
                            continue
                        event_key = f"{log['transactionHash'].hex()}:{log['logIndex']}"
                        if event_key in sent_events:
                            continue
                        trade = handler.decode_trade(log, pool)
                        if trade is not None:
                            notify_trade(pool, trade, log)
                            sent_events[event_key] = int(log["blockNumber"])
                last_block = end
                start = end + 1
                cutoff = last_block - 1_000
                sent_events = {
                    event: block for event, block in sent_events.items() if block >= cutoff
                }
        except Exception:
            logger.exception("Monitoring %s failed; retrying without advancing block", chain)
        time.sleep(POLL_INTERVAL)


def run_chain(chain: str, pools: list[Pool]) -> None:
    while True:
        try:
            watch_chain(chain, pools)
        except Exception:
            logger.exception("Could not start monitoring %s; retrying in 10 seconds", chain)
            time.sleep(10)


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not TELEGRAM_CONF.is_file():
        raise FileNotFoundError(f"Telegram config not found: {TELEGRAM_CONF}")
    pools = load_pools()
    pools_by_chain: dict[str, list[Pool]] = {}
    for pool in pools:
        pools_by_chain.setdefault(pool.chain, []).append(pool)
    threads = [
        threading.Thread(
            target=run_chain,
            args=(chain, chain_pools),
            name=f"monitor-{chain}",
            daemon=True,
        )
        for chain, chain_pools in pools_by_chain.items()
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


if __name__ == "__main__":
    main()
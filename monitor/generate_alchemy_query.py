#!/usr/bin/env python3

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from monitor.monitor import POOL_FILE, Pool, V3_SWAP_TOPIC, load_pools  # noqa: E402
from pricing import normalize_chain  # noqa: E402


def generate_query(chain: str, pools: list[Pool]) -> str:
    canonical_chain = normalize_chain(chain)
    chain_pools = [pool for pool in pools if pool.chain == canonical_chain]
    if not chain_pools:
        raise ValueError(f"No pools configured for {canonical_chain}")

    unsupported_pools = [
        pool
        for pool in chain_pools
        if pool.protocol != "uniswap" or pool.version != "v3"
    ]
    if unsupported_pools:
        entries = ", ".join(
            f"{pool.protocol}:{pool.chain}:{pool.version or 'default'}:{pool.address}"
            for pool in unsupported_pools
        )
        raise ValueError(
            "The query generator currently supports only Uniswap V3 pools. "
            f"Unsupported entries for {canonical_chain}: {entries}"
        )

    addresses = sorted({pool.address for pool in chain_pools}, key=str.lower)
    address_lines = "\n".join(f'        "{address}"' for address in addresses)
    return f"""{{
  block {{
    hash
    number
    timestamp
    logs(filter: {{
      addresses: [
{address_lines}
      ]
      topics: [[
        "{V3_SWAP_TOPIC}"
      ]]
    }}) {{
      data
      topics
      index
      account {{
        address
      }}
      transaction {{
        hash
      }}
    }}
  }}
}}"""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate an Alchemy Custom Webhook query from monitor/pools."
    )
    parser.add_argument(
        "chain",
        help="Chain to include, for example arbitrum or base",
    )
    parser.add_argument(
        "--pools-file",
        type=Path,
        default=POOL_FILE,
        help=f"Pool list to read (default: {POOL_FILE})",
    )
    args = parser.parse_args()

    try:
        pools = load_pools(args.pools_file)
        query = generate_query(args.chain, pools)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    print(query)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

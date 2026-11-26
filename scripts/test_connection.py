"""Explicit FireTuner protocol diagnostic, including from the main menu."""

import argparse
import asyncio
import sys

from civ_mcp.tuner_client import DEFAULT_HOST, DEFAULT_PORT, connect, handshake


async def check_connection(host: str, port: int) -> int:
    try:
        reader, writer = await connect(host, port)
    except OSError as error:
        print(f"FireTuner connection failed at {host}:{port}: {error}. Check that Civ 6 and its Tuner are available.",
              file=sys.stderr)
        return 1

    try:
        identity, states = await handshake(reader, writer)
    except (OSError, asyncio.IncompleteReadError) as error:
        print(f"FireTuner handshake failed at {host}:{port}: {error}. No game command was sent.", file=sys.stderr)
        return 1
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass

    print(f"Game identity: {identity}")
    print("Lua state entries: " + ", ".join(states))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", nargs="?", default=DEFAULT_HOST)
    parser.add_argument("port", nargs="?", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    return asyncio.run(check_connection(args.host, args.port))


if __name__ == "__main__":
    raise SystemExit(main())

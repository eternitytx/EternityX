"""Standard MCP stdio launcher, independent of the calling harness."""

import argparse
import sys
from pathlib import Path

from starlette.concurrency import run_in_threadpool

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters import EternityX
from adapters.eternityx import ask
from adapters.protocol import INSTRUCTIONS, EternityXMCP, register_tools


def create(config):
    api = EternityX(config)
    rights = api.request("capabilities")
    server = EternityXMCP("EternityX Memory", instructions=INSTRUCTIONS, log_level="ERROR")

    def route(path, body=None):
        if path == "handoff":
            return api.tool_handoff(**body)
        return api.request(path, body)

    async def consult(ctx, args):
        return await run_in_threadpool(ask.consult, api, args)

    enabled = api.allow_consult and ask.private_client(rights)
    register_tools(server, rights["access"], lambda ctx: route, consult=consult if enabled else None,
                   draft_access=lambda _: rights.get("features", ()))
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--etxm", action="store_true")
    args = parser.parse_args()
    server = create(args.config)
    server.short_names = args.etxm
    server.run(transport="stdio")

import asyncio
import json
import logging
import os
from pathlib import Path

import anyio

from ..bootstrap import Registry
from ..bootstrap.schema import Config
from ..infrastructure.workspace import Workspace
from .cli import PROFILE
from .stdio import INTERFACE_VERSION, current_policy, endpoint, identity, settings


async def serve(config: Config, registry: Registry, workspace: Workspace):
    from .mcp import create_server, session

    slots = anyio.CapacityLimiter(4)
    server = create_server(PROFILE, config, registry, workspace, slots)
    jobs = None
    stopped = asyncio.Event()
    clients = 0
    idle = asyncio.get_running_loop().call_later(20, stopped.set)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        nonlocal clients, jobs
        try:
            try:
                current = await asyncio.to_thread(current_policy, PROFILE, config)
            except (OSError, ValueError):
                writer.write(b'{"error":"CONFIGURATION_MISMATCH"}\n')
                return
            hello = {
                "status": "ready",
                "interface_version": INTERFACE_VERSION,
                "workspace_id": identity(config),
                "configuration": current.fingerprint,
                "pid": os.getpid(),
                "clients": clients,
                "active_requests": slots.borrowed_tokens,
                "request_limit": slots.total_tokens,
            }
            writer.write(json.dumps(hello).encode() + b"\n")
            action = await asyncio.wait_for(reader.readline(), timeout=5)
            if action and not stopped.is_set():
                idle.cancel()
                clients += 1
                try:
                    if action == b"stdio\n":
                        if config.features.mcp:
                            await session(server, reader, writer)
                    else:
                        from .http import listen
                        from .jobs import Jobs

                        if jobs is None:
                            jobs = Jobs(config, registry, workspace)
                        await listen(jobs, server, json.loads(action), reader, writer)
                finally:
                    clients -= 1
                    if clients == 0:
                        stopped.set()
        finally:
            writer.close()

    address = endpoint(config)
    address.unlink(missing_ok=True)
    async with await asyncio.start_unix_server(handle, address, limit=1024 * 1024):
        await stopped.wait()
    if jobs is not None:
        await asyncio.to_thread(jobs.close)


def main():
    config = settings(PROFILE)
    with Registry(config) as registry, registry.workspace() as workspace:
        log = logging.getLogger("knowledge_hub.runtime")
        handler = logging.FileHandler(Path(config.workspace) / "core.jsonl")
        handler.setFormatter(
            logging.Formatter('{"event":"%(message)s","pid":%(process)d}')
        )
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.info("workspace_opened")
        asyncio.run(serve(config, registry, workspace))


if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        raise SystemExit(75) from None

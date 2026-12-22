import hashlib
import json
import os
import select
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from ..bootstrap.local import local_config
from ..bootstrap.schema import Config

INTERFACE_VERSION = "1"


def settings(profile: Path) -> Config:
    config = local_config(profile)
    if config.workspace == ":temporary:":
        raise ValueError
    config.workspace = str(Path(config.workspace).resolve())
    return config


def current_policy(profile: Path, initial: Config) -> Config:
    current = settings(profile)
    live_fields = {"retrieval": {"allowed_collections"}}
    if current.model_dump(exclude=live_fields) != initial.model_dump(
        exclude=live_fields
    ):
        raise PermissionError
    return current


def effective_collections(profile: Path, initial: Config):
    live = current_policy(profile, initial).retrieval.allowed_collections
    original = initial.retrieval.allowed_collections
    return (
        live
        if original is None
        else [key for key in original if live is None or key in live]
    )


def identity(config: Config):
    return hashlib.sha256(os.fsencode(config.workspace)).hexdigest()


def endpoint(config: Config):
    directory = Path(f"/tmp/knowledge-hub-{os.getuid()}")
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077 or not directory.is_dir():
        raise PermissionError
    return directory / identity(config)


def relay(channel: socket.socket):
    channel.settimeout(None)
    while True:
        ready, _, _ = select.select([0, channel], [], [])
        if channel in ready:
            data = channel.recv(65536)
            if not data:
                raise ConnectionError
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
        if 0 in ready:
            data = os.read(0, 65536)
            if not data:
                channel.shutdown(socket.SHUT_WR)
                while channel.recv(65536):
                    pass
                return
            channel.sendall(data)


def connect(
    profile: Path,
    *,
    status: bool,
    workspace_id: str | None,
    interface_version: str | None,
    ready_timeout_ms: int,
    listener: str | None = None,
    port: int | None = None,
    container: bool = False,
) -> int:
    try:
        config = settings(profile)
        if not config.features.mcp and not status and listener != "start":
            raise ValueError
        address = endpoint(config)
        deadline = time.monotonic() + ready_timeout_ms / 1000
        child = None
        reported_wait = False
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_UNIX) as channel:
                channel.settimeout(max(0.001, deadline - time.monotonic()))
                try:
                    channel.connect(str(address))
                except (FileNotFoundError, ConnectionRefusedError):
                    if status:
                        print(
                            json.dumps(
                                {"status": "stopped", "workspace_id": identity(config)}
                            )
                        )
                        return 0
                    if child is None or child.poll() == 75:
                        if child is not None and not reported_wait:
                            print(
                                "CORE_WAITING_FOR_WORKSPACE",
                                file=sys.stderr,
                                flush=True,
                            )
                            reported_wait = True
                        child = subprocess.Popen(
                            [
                                sys.executable,
                                "-I",
                                "-m",
                                "mcp_knowledge_hub.interfaces.owner",
                            ],
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=True,
                        )
                    elif child.returncode is not None:
                        print("CORE_START_FAILED", file=sys.stderr)
                        return 2
                    time.sleep(0.04)
                    continue
                with channel.makefile("rb") as stream:
                    hello = json.loads(stream.readline(4096))
                if hello.get("error") == "CONFIGURATION_MISMATCH":
                    print("CONFIGURATION_MISMATCH", file=sys.stderr)
                    return 2
                if hello["workspace_id"] != identity(config) or workspace_id not in (
                    None,
                    hello["workspace_id"],
                ):
                    print("WORKSPACE_MISMATCH", file=sys.stderr)
                    return 2
                version = hello["interface_version"]
                if version != INTERFACE_VERSION or interface_version not in (
                    None,
                    version,
                ):
                    print("INTERFACE_MISMATCH", file=sys.stderr)
                    return 2
                if hello.pop("configuration") != config.fingerprint:
                    print("CONFIGURATION_MISMATCH", file=sys.stderr)
                    return 2
                if status:
                    print(json.dumps(hello))
                elif listener:
                    request = {
                        "command": listener,
                        "container": container,
                        "port": config.mcp.port if port is None else port,
                        "token": os.getenv("HUB_MCP_TOKEN", ""),
                    }
                    channel.sendall(json.dumps(request).encode() + b"\n")
                    with channel.makefile("rb") as reader:
                        ready = json.loads(reader.readline(4096))
                    if "error" in ready:
                        print(ready["error"], file=sys.stderr)
                        return 2
                    channel.settimeout(None)
                    signal.signal(signal.SIGTERM, signal.default_int_handler)
                    print(ready["url"], flush=True)
                    try:
                        channel.recv(1)
                    except KeyboardInterrupt:
                        channel.shutdown(socket.SHUT_WR)
                        while channel.recv(1):
                            pass
                        return 0
                    return 2
                else:
                    channel.sendall(b"stdio\n")
                    relay(channel)
                return 0
        raise TimeoutError
    except TimeoutError:
        print("CORE_READY_TIMEOUT", file=sys.stderr)
    except (ValueError, OSError, KeyError):
        print("MCP_CONNECTION_ERROR", file=sys.stderr)
    return 2

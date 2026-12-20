from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from threading import Event

import pytest

from mcp_knowledge_hub.infrastructure import ResourcePool


def test_resources_open_on_first_use_and_close_with_the_pool():
    events = []

    @contextmanager
    def load():
        events.append("open")
        try:
            yield object()
        finally:
            events.append("close")

    with ResourcePool() as pool:
        scope = pool.scope(workspace="demo", configuration="config-a")
        assert events == []
        with scope.use(load, model="model", version="1", device="cpu") as first:
            assert events == ["open"]
        with scope.use(load, model="model", version="1", device="cpu") as second:
            assert first is second
        assert events == ["open"]
    assert events == ["open", "close"]
    with (
        pytest.raises(RuntimeError, match="closed"),
        scope.use(load, model="model", version="1", device="cpu"),
    ):
        pytest.fail("closed resource was reused")


def test_every_resource_key_dimension_is_isolated():
    @contextmanager
    def load():
        yield object()

    with ResourcePool() as pool:

        def acquire(
            workspace="demo",
            configuration="config-a",
            model="m",
            version="1",
            device="cpu",
        ):
            scope = pool.scope(workspace=workspace, configuration=configuration)
            with scope.use(load, model=model, version=version, device=device) as value:
                return value

        assert acquire() is acquire()
        assert (
            len(
                {
                    acquire(),
                    acquire(workspace="test"),
                    acquire(configuration="config-b"),
                    acquire(model="other"),
                    acquire(version="2"),
                    acquire(device="gpu"),
                }
            )
            == 6
        )


def test_same_model_is_exclusive_but_other_devices_can_run():
    attempted = Event()
    entered = Event()
    with ResourcePool() as pool, ThreadPoolExecutor(max_workers=2) as executor:
        scope = pool.scope(workspace="demo", configuration="config-a")

        def use(device):
            return scope.use(
                lambda: nullcontext(object()), model="m", version="1", device=device
            )

        def compete():
            attempted.set()
            with use("cpu") as value:
                entered.set()
                return value

        with use("cpu") as first:
            future = executor.submit(compete)
            assert attempted.wait(2)
            with use("gpu") as other:
                assert first is not other
            assert not entered.wait(0.05)
        assert future.result(2) is first


def test_close_drains_active_users_before_releasing_resources():
    closing = Event()
    released = Event()

    @contextmanager
    def load():
        try:
            yield object()
        finally:
            released.set()

    with ResourcePool() as pool, ThreadPoolExecutor(max_workers=1) as executor:
        scope = pool.scope(workspace="demo", configuration="config-a")

        def close():
            closing.set()
            pool.close()

        with scope.use(load, model="m", version="1", device="cpu"):
            future = executor.submit(close)
            assert closing.wait(2)
            assert not released.wait(0.05)
        future.result(2)
        assert released.is_set()

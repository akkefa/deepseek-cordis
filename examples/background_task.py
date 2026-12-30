"""Run background work, change its config while it runs, and stop it cleanly."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from deepseek_cordis import Context, Fiber


def poller(ctx: Context, config: object) -> object:
    settings = {"source": config}
    print("poller started")

    async def poll() -> None:
        signal = ctx.fiber.signal
        while not signal.aborted:
            print("polling", settings["source"])
            await asyncio.sleep(0.01)
        print("last batch saved")

    def apply_update(fiber: Fiber, config: object, next_: Callable[[], Awaitable[object]]) -> None:
        # Not calling next_() keeps this activation instead of restarting it.
        settings["source"] = config
        print("switched to", config)

    ctx.on("internal/update", apply_update)
    ctx.fiber.task(poll)
    return lambda: print("connection closed")


async def main() -> None:
    root = Context()
    fiber = await root.use(poller, "orders")
    await asyncio.sleep(0)
    await fiber.update("invoices")
    await asyncio.sleep(0.015)
    await fiber.dispose()  # Waits for poll() before closing the connection.
    assert fiber.effective_config == "invoices"
    assert root.registry.size == 0


if __name__ == "__main__":
    asyncio.run(main())

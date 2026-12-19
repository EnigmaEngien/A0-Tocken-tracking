import asyncio
import time


_revision = 0


async def _send(revision):
    try:
        from helpers import ws_manager

        await ws_manager.send_data(
            "token_tracking_changed",
            {"revision": revision, "ts": time.time()},
        )
    except Exception:
        # Periodic UI refresh remains available if WebSocket delivery is unavailable.
        pass


def changed():
    """Best-effort browser notification on the active framework event loop."""
    global _revision
    _revision += 1
    try:
        asyncio.get_running_loop().create_task(_send(_revision))
    except RuntimeError:
        # Unit tests and offline lifecycle checks may not have an event loop.
        pass

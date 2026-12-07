import asyncio
from pathlib import Path
from time import time

from airflow.triggers.base import BaseEventTrigger, TriggerEvent


def next_ready_file(directory: str) -> Path | None:
    cutoff = time() - 30
    candidates = []

    for path in Path(directory).glob("*.edi"):
        try:
            modified = path.stat().st_mtime
        except FileNotFoundError:
            continue
        if modified <= cutoff:
            candidates.append((modified, path))

    return min(candidates)[1] if candidates else None


class EdiFileTrigger(BaseEventTrigger):
    def __init__(self, directory: str):
        super().__init__()
        self.directory = directory

    def serialize(self):
        return f"{__name__}.EdiFileTrigger", {"directory": self.directory}

    async def run(self):
        while True:
            now = int(time())
            next_notice = await self.asset_state_store.aget("next_notice", default=0)

            if now >= next_notice and await asyncio.to_thread(
                next_ready_file, self.directory
            ):
                await self.asset_state_store.aset("next_notice", now + 30)
                yield TriggerEvent({"ready_at": now})

            await asyncio.sleep(5)

"""Choosing, and only on request downloading, a local model through the user's own Ollama."""

import asyncio
import json
from contextlib import suppress

import httpx2 as httpx

from .errors import ArogoError
from .models import ApprovalTrue, Model, ModelName
from .ollama import OllamaProvider, physical_memory_bytes

RECOMMENDED = "qwen3.5:9b-q4_K_M"  # docs/local-model-evaluation.md
DOWNLOAD_BYTES = 6_600_000_000  # https://ollama.com/library/qwen3.5:9b-q4_K_M


class LocalChoice(Model):
    model: ModelName


class DownloadApproval(Model):
    model: ModelName
    size_bytes: int  # The size the operator saw.
    approve: ApprovalTrue


class Failed(Exception):
    """A download problem in words for the user."""


class LocalSetup:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.task: asyncio.Task | None = None
        self.progress: dict | None = None

    async def status(self) -> dict:
        """What is installed. Asks only the loopback Ollama address and downloads nothing."""
        found = []
        try:
            async with asyncio.timeout(4):
                tags = await OllamaProvider(self.client, RECOMMENDED)._json("/api/tags")
            for entry in tags["models"][:32]:
                if entry.get("remote_host") or entry.get("remote_model"):
                    continue
                if "cloud" not in entry["name"].lower():
                    found.append({"model": entry["name"], "size_bytes": entry["size"]})
            running = True
        except (ArogoError, TimeoutError, KeyError, TypeError, AttributeError):
            running = False
        return {
            "running": running,
            "models": found,
            "recommended": {
                "model": RECOMMENDED,
                "size_bytes": DOWNLOAD_BYTES,
                "installed": any(m["model"] == RECOMMENDED for m in found),
            },
            "memory_bytes": physical_memory_bytes(),
            "download": self.progress,
        }

    def download(self, approval: DownloadApproval) -> None:
        if (approval.model, approval.size_bytes) != (RECOMMENDED, DOWNLOAD_BYTES):
            raise ArogoError("download_changed", "Review the model and its size again.", 409)
        if self.task and not self.task.done():
            raise ArogoError("download_running", "The download is already in progress.", 409)
        self.progress = {"state": "downloading", "completed": 0, "error": None}
        self.task = asyncio.create_task(self._pull())

    async def _pull(self) -> None:
        layers: dict[str, tuple[int, int]] = {}
        try:
            async with self.client.stream(
                "POST", "/api/pull", json={"model": RECOMMENDED}, timeout=httpx.Timeout(300)
            ) as response:
                if response.status_code != 200:
                    raise Failed("Ollama refused the download.")
                async for line in response.aiter_lines():
                    event = json.loads(line)
                    if event.get("error"):
                        raise Failed("Ollama could not download the model.")
                    if event.get("digest") and event.get("total"):
                        layers[event["digest"]] = (event.get("completed", 0), event["total"])
                    if sum(total for _, total in layers.values()) > DOWNLOAD_BYTES * 1.05:
                        raise Failed("The download is larger than you approved; stopped.")
                    self.progress["completed"] = sum(done for done, _ in layers.values())
                    if event.get("status") == "success":
                        self.progress["state"] = "done"
                        return
            raise Failed("The download stopped before it finished.")
        except asyncio.CancelledError:
            self.progress = None
            raise
        except Failed as exc:
            self.progress |= {"state": "failed", "error": str(exc)}
        except Exception:  # Whatever went wrong, the download must not appear to continue.
            self.progress |= {"state": "failed", "error": "The connection to Ollama was lost."}

    async def cancel(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task

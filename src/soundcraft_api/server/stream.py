"""``WS /v1/stream``: push meters, RTA, state changes and fade progress to a client."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from ..core.controller import MixerController
from ..core.meters import rta_frequencies

TOPICS = {"meters", "rta", "state", "fades"}
MIN_INTERVAL_SEC = 0.05


def parse_topics(raw: str) -> set[str]:
    topics = {t.strip() for t in raw.split(",") if t.strip()}
    unknown = topics - TOPICS
    if unknown or not topics:
        choices, bad = ", ".join(sorted(TOPICS)), ", ".join(sorted(unknown))
        raise ValueError(f"topics は {choices} から選んでください (不明: {bad})")
    return topics


async def serve_stream(websocket: WebSocket, ctl: MixerController, topics_raw: str, interval: float) -> None:
    """Send ``{"topic": ..., "data": ...}`` messages until the client disconnects.

    meters / rta: the latest frame, only when a new one has arrived.
    state: the paths that changed since the last message (``{path: value}``).
    fades: active fades, whenever they change and once more when the last one ends.
    """
    from .app import json_safe

    try:
        topics = parse_topics(topics_raw)
    except ValueError as exc:
        await websocket.close(code=1008, reason=str(exc)[:120])
        return
    interval = max(MIN_INTERVAL_SEC, interval)
    mixer = ctl.mixer
    pending: dict[str, Any] = {}

    def on_change(path: str, value: float | str) -> None:
        pending[path] = value

    await websocket.accept()
    if "state" in topics:
        mixer.state_listeners.add(on_change)
    last_vu = last_rta = None
    last_fades: list[dict[str, Any]] | None = None
    try:
        while True:
            out: list[dict[str, Any]] = []
            if "meters" in topics and mixer.vu_at is not None and mixer.vu_at != last_vu:
                last_vu = mixer.vu_at
                out.append({"topic": "meters", "data": ctl.get_meters()})
            if "rta" in topics and mixer.rta is not None and mixer.rta_at != last_rta:
                last_rta = mixer.rta_at
                data = ctl.get_spectrum()
                data["raw_db"] = list(mixer.rta)
                data["raw_hz"] = [round(f, 1) for f in rta_frequencies(len(mixer.rta))]
                out.append({"topic": "rta", "data": data})
            if "state" in topics and pending:
                changes = dict(pending)
                pending.clear()
                out.append({"topic": "state", "data": changes})
            if "fades" in topics:
                active = mixer.active_ramps()
                summary = [(f["label"], f["current"]) for f in active]
                if last_fades is None or summary != last_fades:
                    last_fades = summary
                    out.append({"topic": "fades", "data": {"active": active}})
            for msg in out:
                await websocket.send_json(json_safe(msg))
            await asyncio.sleep(interval)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        mixer.state_listeners.discard(on_change)
        with contextlib.suppress(Exception):
            await websocket.close()

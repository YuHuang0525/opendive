#!/usr/bin/env python3
"""Time a spoken request from the end of speech to the first command.

    .venv/bin/python scripts/bench_webrtc.py --runs 4
    .venv/bin/python scripts/bench_webrtc.py --setups flux-sonnet flux-opus --runs 2

The default uses the signed-in Codex CLI. Flux setups use Deepgram and
Anthropic API credits. It never uses the microphone or the
screen: macOS `say` speaks the request and the screenshot is a drawn calculator.
The session is a dry run, so nothing is clicked or typed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import subprocess
import tempfile
import time
import wave
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw

from freefall.config import Config
from freefall.live import LiveAgent, make_backend
from freefall.providers import _http, chatgpt
from freefall.server.session import Session
from freefall.types import Frame

REQUESTS = ["Work out twelve times seven on the calculator.", "Use the calculator to add nine and five."]
KEYS = "789/456*123-0.=+"
WANT = [["1", "2", "*", "7", "="], ["9", "+", "5", "="]]
SETUPS = {
    # name: (voice, planner, stream Codex lines as text, head start)
    "before": ("chatgpt-live:", "chatgpt:", False, False),
    "stream": ("chatgpt-live:", "chatgpt:gpt-6.1-terra", True, False),
    "stream+head-start": ("chatgpt-live:", "chatgpt:gpt-6.1-terra", True, True),
    "flux-sonnet": ("deepgram:flux-general-en", "anthropic:claude-sonnet-5-5", True, True),
    "flux-opus": ("deepgram:flux-general-en", "anthropic:claude-opus-5-5", True, True),
}
CHUNK = 960  # 20 ms of 24 kHz PCM16


def key_box(i: int) -> tuple[int, int, int, int]:
    x, y = 460 + (i % 4) * 95, 240 + (i // 4) * 95
    return x, y, x + 85, y + 85


def calculator() -> bytes:
    im = Image.new("RGB", (1280, 720), "#334")
    d = ImageDraw.Draw(im)
    d.rectangle((440, 120, 840, 640), fill="#111")
    d.text((460, 130), "Calculator", fill="white")
    for i, k in enumerate(KEYS):
        x, y, *_ = key_box(i)
        d.rectangle(key_box(i), fill="#555")
        d.text((x + 38, y + 35), k, fill="white")
    buf = BytesIO()
    im.save(buf, "JPEG", quality=75)
    return buf.getvalue()


def speech(text: str, folder: Path) -> bytes:
    aiff, wav = folder / "s.aiff", folder / "s.wav"
    subprocess.run(["say", "-o", str(aiff), text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@24000", "-c", "1", str(aiff), str(wav)], check=True)
    with wave.open(str(wav)) as w:
        pcm = w.readframes(w.getnframes())
    last = max(i for i in range(0, len(pcm) - 1, 2) if abs(int.from_bytes(pcm[i : i + 2], "little", signed=True)) > 300)
    return pcm[: last + 2]


def pressed(lines: list[str]) -> list[str]:
    out = []
    for line in lines:
        part = line.split()
        if part[:1] == ["click"] and len(part) >= 3 and part[1].isdigit() and part[2].isdigit():
            x, y = int(part[1]), int(part[2])
            hit = [
                KEYS[i]
                for i in range(16)
                if key_box(i)[0] <= x <= key_box(i)[2] and key_box(i)[1] <= y <= key_box(i)[3]
            ]
            out += hit or ["?"]
    return out


async def one(setup: str, n: int, pcm: bytes, data_dir: str, handoff_only: bool) -> dict:
    voice, provider, stream, head_start = SETUPS[setup]
    cfg = Config(
        provider=provider,
        decider="local",
        grounder="",
        codex_stream=stream,
        head_start=head_start and not handoff_only,
        data_dir=data_dir,
    )
    s = Session(cfg)
    s.ring.push(Frame(calculator(), 1280, 720, s.clock.now()))
    marks: dict[str, float] = {}
    lines: list[str] = []

    async def emit(kind, **data):
        now = time.perf_counter()
        if kind == "live.transcript" and data.get("role") == "user" and not data.get("final"):
            marks["words"] = now
        elif kind == "computer.commands":
            for c in data["cmds"]:
                lines.append(c["line"])
                marks.setdefault("first_command", now)
                s.resolve(c["cmd_id"], {"ok": True})

    s.emit, s.local = emit, False
    agent = LiveAgent(s, make_backend(voice, cfg), None, None)
    t = time.perf_counter()
    await agent.start()
    connect_ms = (time.perf_counter() - t) * 1000
    s.live = agent
    real = agent.tool_task

    async def tool_task(op="status", text=""):
        marks.setdefault("handed_over", time.perf_counter())
        texts.append(text)
        if handoff_only:
            return {"ok": True}
        result = await real(op, text)
        planners.append(s.job_provider)
        return result

    planners: list = []
    texts: list[str] = []
    agent.tool_task = tool_task
    try:
        start, i = time.perf_counter() + 0.5, 0
        deadline = start + (14 if handoff_only else 25)
        while time.perf_counter() < deadline:
            chunk = pcm[i * CHUNK : (i + 1) * CHUNK]
            agent.feed_audio(chunk.ljust(CHUNK, b"\0"))
            if chunk:
                marks["speech_end"] = time.perf_counter()
            i += 1
            if agent.closed or (s.job is not None and s.job.done()) or (handoff_only and "handed_over" in marks):
                break
            await asyncio.sleep(max(0, start + i * 0.02 - time.perf_counter()))
    finally:
        offset = time.perf_counter() - s.clock.now()
        said = [x["agent"] for x in agent.trace if "agent" in x] + [agent.agent_text]
        heads = [
            (round((x["t"] + offset - marks["speech_end"]) * 1000), x["head_start"])
            for x in agent.trace
            if "head_start" in x
        ]
        await s.close()
    end = marks.get("speech_end", 0)
    ms = {k: round((marks[k] - end) * 1000) for k in ("words", "handed_over", "first_command") if k in marks}
    return dict(
        setup=setup, request=n, handed=texts, missed=sum(str(c).startswith("missed-") for c in agent._answered), connect=round(connect_ms), **ms, said=" | ".join(filter(None, said)), guesses=heads, hit=getattr(planners[0], "hit", None) if planners else None, lines=lines,
        correct=pressed(lines) == WANT[n], errors=agent.metrics.errors,
    )  # fmt: skip


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=4)
    ap.add_argument("--handoff-only", action="store_true", help="stop once the request is handed over (no planner)")
    ap.add_argument("--setups", nargs="+", choices=SETUPS, default=["before", "stream", "stream+head-start"])
    ap.add_argument("--json", type=Path, help="also write every run here")
    ap.add_argument("--say", help="say this instead, such as speech that should not start anything")
    args = ap.parse_args()
    flux = any(SETUPS[name][0].startswith("deepgram:") for name in args.setups)
    if flux:
        if not Config().api_key("deepgram") or (not args.handoff_only and not Config().api_key("anthropic")):
            ap.error("Flux setups require DEEPGRAM_API_KEY and, unless --handoff-only, ANTHROPIC_API_KEY")
    # Use identical audio in head-to-head runs. Custom speech is always verbatim.
    requests = [args.say] if args.say else REQUESTS
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        clips = [speech(r, Path(tmp)) for r in requests]
        try:
            for run in range(args.runs):  # interleaved, so a slow minute hits every setup
                for setup in args.setups:
                    n = run % len(requests)
                    rows.append(await one(setup, n, clips[n], tmp, args.handoff_only))
                    print(json.dumps(rows[-1]), flush=True)
        finally:
            await chatgpt.close_all()
            await _http.aclose_all()
    if args.json:
        args.json.write_text(json.dumps(rows, indent=1) + "\n")
    print("\nms after the end of speech, median (min-max)")
    for setup in args.setups:
        mine = [r for r in rows if r["setup"] == setup]
        cols = []
        for k in ("words", "handed_over", "first_command"):
            v = [r[k] for r in mine if k in r]
            cols.append(f"{k} {statistics.median(v):.0f} ({min(v)}-{max(v)})" if v else f"{k} -")
        print(f"{setup:18} {' | '.join(cols)} | correct {sum(r['correct'] for r in mine)}/{len(mine)}")


if __name__ == "__main__":
    asyncio.run(main())

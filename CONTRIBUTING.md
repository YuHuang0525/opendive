# Contributing

## Setup

```bash
make venv     # .venv with the test and WebRTC dependencies
make test     # Python and Swift tests
make ci       # what CI runs: linters, all tests, the tree checks
make fmt      # format the Python code
```

## Rules

1. **Tests stay offline.** No network, no real screen, no real input. Use `providers/fake.py`, `decide/fake.py`, `httpx.MockTransport`, `tests/codex_stub.py` and synthetic frames.
2. **Dry-run stays the default.** Anything that acts goes through `act/executor.py`, the safety gate and the kill switch.
3. **The safety gate never gets looser.** `tests/test_gate_never_laxer.py` checks it against recorded verdicts.
4. **No telemetry or analytics.**
5. **Pin exact versions** of any new dependency and say why it is needed.
6. **No secrets** in code, tests, fixtures or git history.

## Where things are

| Path | What is there |
|---|---|
| `app/` | The Mac app (Swift) |
| `src/opendive/` | The Python "brain": planner loop, models, voice, safety |
| `src/opendive/live/chatgpt.py` | Voice over WebRTC |
| `src/opendive/brain/head_start.py` | Planning before a request is confirmed |
| `src/opendive/providers/chatgpt.py` | The planner on a ChatGPT plan |
| `src/opendive/safety/` | The safety gate and the kill switch |
| `protocol/` | How the app and the brain talk |

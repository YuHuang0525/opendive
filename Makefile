# OpenDive: one-word entry points. Everything stays inside this folder (.venv, app/build).
PY := .venv/bin/python
CLI := $(PY) -m opendive.cli
RUFF := uvx --quiet ruff@0.17.6
# Own temp folder: the shared system one is cleaned up by other pytest runs on
# the same machine, which fails tests at setup.
PYTEST := $(PY) -m pytest -p no:cacheprovider --basetemp .scratch/pytest-tmp

.PHONY: help app app-debug app-stable brain-only open brain doctor demo dmg dmg-check venv \
	test test-python test-swift fmt ci lint lint-swift check-tree bench-speed bench-voice bench-report icon clean

help:
	@echo "make app          build OpenDive.app and its Python brain (scripts/install.sh)"
	@echo "make app-stable   same, signed with a local identity so rebuilds keep macOS permissions"
	@echo "make app-debug    same as make app, with a faster debug build"
	@echo "make open         open app/build/OpenDive.app"
	@echo "make doctor       check permissions, sign-ins and models, with fixes in plain words"
	@echo "make demo         safe dry run in the terminal with a scripted model (no key)"
	@echo "make brain        run the brain by hand on ws://127.0.0.1:8785 (the app starts one by itself)"
	@echo "make test         Python and Swift tests"
	@echo "make ci           lint, all tests and the tree checks"
	@echo "make fmt          format the Python code"
	@echo "make bench-voice  time spoken requests (ChatGPT by default, optional Flux + Claude)"
	@echo "make bench-speed  time the planner loop offline"
	@echo "make dmg          dist/OpenDive.dmg with the brain inside (scripts/build_dmg.sh)"
	@echo "make clean        remove .venv and build output"

app:
	scripts/install.sh

app-debug:
	scripts/install.sh --debug

app-stable:
	OPENDIVE_LOCAL_SIGN=1 scripts/install.sh

brain-only:
	scripts/install.sh --brain

open:
	open app/build/OpenDive.app

$(PY):
	scripts/install.sh --brain

brain: $(PY)
	$(CLI) serve

doctor: $(PY)
	$(CLI) doctor

demo: $(PY)
	$(CLI) run --provider fake:demo --decider local --text "show me a dry run"

dmg:
	scripts/build_dmg.sh

dmg-check:
	scripts/check_dmg.sh

icon:
	swift app/scripts/make_icon.swift

# For tests only: unlike scripts/install.sh, it never tells the installed app where its brain is.
venv:
	@if [ ! -x $(PY) ]; then if command -v uv >/dev/null 2>&1; then uv venv --quiet --python ">=3.12,<3.14" .venv; else python3 -m venv .venv; fi; fi
	@if command -v uv >/dev/null 2>&1; then uv pip install --quiet --python $(PY) -e '.[dev,webrtc]'; else $(PY) -m pip install --quiet --disable-pip-version-check -e '.[dev,webrtc]'; fi
	@mkdir -p .scratch

test: test-python test-swift

test-python: venv
	$(PYTEST)

test-swift:
	app/scripts/test.sh

ci: lint test-python lint-swift test-swift check-tree
	@echo "make ci: PASS"

lint:
	$(RUFF) check .
	$(RUFF) format --check .

fmt:
	$(RUFF) check --fix .
	$(RUFF) format .

# A bare @State attribute fails to build with the macOS 27 SDK under Command
# Line Tools (it is a macro there whose plugin ships only with Xcode). Views use
# @ViewState (app/Sources/*/ViewState.swift) instead. Comment lines are skipped.
lint-swift:
	@if grep -rnE '@(SwiftUI\.)?State([^A-Za-z0-9_]|$$)' app/Sources app/Tests | grep -vE '^[^:]+:[0-9]+:[[:space:]]*//'; then \
		echo "bare @State found: use @ViewState instead"; exit 1; fi

# Secrets, private paths and merge conflict markers in tracked files.
check-tree: venv
	$(PY) scripts/ci/gate.py leaks
	$(PY) scripts/ci/gate.py conflicts

bench-speed: venv
	$(PY) scripts/bench_speed.py $(ARGS)

bench-voice: venv
	$(PY) scripts/bench_webrtc.py $(ARGS)

# BENCHMARKS.md, rendered from the raw runs in benchmarks/ (never edit it by hand).
bench-report: venv
	$(PY) scripts/bench_report.py

clean:
	rm -rf .venv app/build app/.build build/dmg dist .scratch

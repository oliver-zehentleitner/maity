PY ?= $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)

.PHONY: check lint format typecheck test split-check split-deps split-ranges parser-golden dev lock lock-check release-build

check: lint typecheck test

# Two packages from this directory: maity (src/) and maity-runner (runner/src/, runner/pyproject.toml),
# linted, typed and tested together.
SOURCES = src runner/src tests

lint:
	$(PY) -m ruff check $(SOURCES)
	$(PY) -m black --check $(SOURCES)

format:
	$(PY) -m ruff check --fix $(SOURCES)
	$(PY) -m black $(SOURCES)

typecheck:
	$(PY) -m mypy $(SOURCES)
	$(PY) -m mypy --platform win32 --follow-imports=silent src/maity/winacl.py src/maity/state.py \
		src/maity/runner/skillop.py runner/src/maity_runner/skills.py src/maity/waitmark.py

# TESTS: some test files only (`make test TESTS="tests/test_cli_split.py"`); the whole suite without.
test:
	$(PY) -m pytest -q $(TESTS)

# tools/split_check.py: that code moved out of src/maity/cli.py since BASE is moved unchanged,
# with the same help and routing (`make split-check BASE=<commit>`); `split-deps` lists what each
# top-level definition of the client's modules uses (NAMES="a b" for some), `split-ranges` the
# lines of each definition of MODULE (maity.cli by default).
split-check:
	@test -n "$(BASE)" || { echo "split-check: give BASE=<commit>"; exit 2; }
	$(PY) tools/split_check.py check $(BASE)

split-deps:
	$(PY) tools/split_check.py deps $(NAMES)

split-ranges:
	$(PY) tools/split_check.py ranges $(MODULE)

# Writes tests/data/cli_parser.json, the parser's options and texts that test_cli_split pins.
parser-golden:
	MAITY_WRITE_PARSER_GOLDEN=1 $(PY) -m pytest -q tests/test_cli_split.py -k pinned

# The tools from requirements/dev.txt with their hashes, the CLI and the runner editable without
# build isolation (setuptools comes from the lock), as CI installs them.
dev:
	python3 -m venv .venv
	.venv/bin/pip install -q --require-hashes -r requirements/dev.txt
	.venv/bin/pip install -q --no-deps --no-build-isolation -e . -e runner

# The release build's tools, pinned with hashes in requirements/release.txt (release-cli.yml),
# and the dev extra's in requirements/dev.txt (CI's cli jobs, `make dev`), compiled with the
# hub's dev lock as constraints, so black, ruff, mypy and pytest are the hub's versions.
# `make lock` after changing requirements/release.in or the dev extra, with the uv that
# hub/requirements/tools.txt pins. `lock-check` recompiles copies without their hashes, so every
# hash is fetched again and compared, and checks that pyproject.toml's build backend and dev
# extra and runner/pyproject.toml's build backend (it has no dev extra) pin release.in's
# setuptools, which release-build builds both packages with (../tools/lock_check.py, the one
# recipe of the four lock checks).
# Python 3.11: the oldest the CLI supports and the release build's.
UV ?= uv
LOCK = $(UV) pip compile --quiet --generate-hashes --universal --python-version 3.11 \
	--custom-compile-command "make lock"

lock:
	$(LOCK) requirements/release.in -o requirements/release.txt
	$(LOCK) pyproject.toml --extra dev -c ../hub/requirements/dev.txt -o requirements/dev.txt

lock-check:
	@python3 ../tools/lock_check.py locks \
		--copy pyproject.toml requirements/release.in ../hub/requirements/dev.txt \
		--lock requirements/release.txt requirements/dev.txt \
		-- $(MAKE) -s --no-print-directory -f "$(CURDIR)/Makefile" lock \
	&& python3 ../tools/lock_check.py pins setuptools pyproject.toml requirements/release.in --extra dev \
	&& python3 ../tools/lock_check.py pins setuptools runner/pyproject.toml requirements/release.in \
	&& echo "lock-check: requirements/release.txt and dev.txt match release.in, pyproject.toml and the hub's dev pins"

# The sdists and wheels from the locked tools only: a fresh environment with nothing but
# requirements/release.txt as wheels only (a package with only an sdist would be built with
# unhashed build tools), and a build without isolation, so nothing else is downloaded. Both
# packages, each into its own directory under ../dist: maity in dist/maity, maity-runner in
# dist/maity-runner (release-cli.yml uploads them in that order).
BUILD_ENV ?= $(CURDIR)/.release-env

release-build:
	rm -rf "$(BUILD_ENV)" ../dist
	python3 -m venv "$(BUILD_ENV)"
	"$(BUILD_ENV)/bin/python" -m pip install --quiet --require-hashes --no-deps --only-binary :all: -r requirements/release.txt
	"$(BUILD_ENV)/bin/python" -m build --no-isolation --outdir ../dist/maity .
	"$(BUILD_ENV)/bin/python" -m build --no-isolation --outdir ../dist/maity-runner runner
	"$(BUILD_ENV)/bin/python" -m twine check --strict ../dist/maity/* ../dist/maity-runner/*

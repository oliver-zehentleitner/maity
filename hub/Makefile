# The hub's checks. `make check` is what CI runs and what has to be green
# before a pull request.

# PYTHON is hub/.venv's (from `make dev`) when it exists, else python3, the one CI's
# setup-python brings; `PYTHON=…` names another. Absolute, since `rechain` runs from the root,
# and quoted at every use, since the checkout's path may hold a space.
PYTHON ?= $(if $(wildcard .venv/bin/python),$(CURDIR)/.venv/bin/python,python3)
UV ?= uv

# In a runner placement pip cannot write ~/.cache/pip; its cache goes to the placement's
# scratch instead, unless PIP_CACHE_DIR is set already.
ifneq ($(MAITY_SCRATCH),)
export PIP_CACHE_DIR ?= $(MAITY_SCRATCH)/pip-cache
endif

.PHONY: dev install format check lint typecheck test revision rechain lock lock-upgrade lock-check \
	tools-env _tools-env-guard release-build release-check

# hub/.venv with the tested set, made inside make, so a sandbox that allows `make` but
# not a bare `python3 -m venv` can set it up (as cli's `make dev`). Wheels only, as in
# release-build: a hashed sdist would make pip install its build backend unpinned.
dev:
	python3 -m venv .venv
	.venv/bin/python -m pip install -q --require-hashes --only-binary :all: \
		-r requirements/dev.txt -r requirements/build.txt
	.venv/bin/python -m pip install -q --no-deps --no-build-isolation -e .

# The tested set: every dependency pinned with hashes in requirements/, the
# hub itself on top without resolving anything again, into PYTHON's environment.
install:
	"$(PYTHON)" -m pip install --require-hashes -r requirements/dev.txt -r requirements/build.txt
	"$(PYTHON)" -m pip install --no-deps --no-build-isolation -e .

format:
	"$(PYTHON)" -m black src tests scripts hatch_build.py
	"$(PYTHON)" -m ruff check --fix src tests scripts hatch_build.py

check: lint typecheck test

lint:
	"$(PYTHON)" -m black --check src tests scripts hatch_build.py
	"$(PYTHON)" -m ruff check src tests scripts hatch_build.py

typecheck:
	"$(PYTHON)" -m mypy

# One worker per core (pytest-xdist); `make test PYTEST_ARGS=` runs the suite in one process.
PYTEST_ARGS ?= -n auto

test:
	"$(PYTHON)" -m pytest $(PYTEST_ARGS)

# make revision m="add the tasks"
revision:
	"$(PYTHON)" scripts/new_revision.py "$(m)"

# After merging origin/main: hang the branch's new migration on main's head.
rechain:
	cd .. && "$(PYTHON)" tools/rechain.py

# The locks in requirements/: runtime (the image), dev (CI and `install`,
# with the runtime pins as constraints), build (hatchling, with the dev pins
# as constraints), tools (uv itself, for lock-check in CI) and release (what
# builds and checks the sdist and wheel, with the build pins as constraints).
# `lock` keeps every pin and only follows pyproject.toml; `lock-upgrade`
# moves everything to the newest versions that resolve. Either way, commit
# the five files and let CI prove them on all three engines. Python 3.12: the oldest the hub
# supports, the image's.
LOCK = $(UV) pip compile --quiet --generate-hashes --universal --python-version 3.12 \
	--custom-compile-command "make lock"

lock:
	$(MAKE) --no-print-directory _lock DIR=requirements FLAGS=

# `make lock-upgrade PACKAGE=fastapi` moves only that package (and what it needs).
lock-upgrade:
	$(MAKE) --no-print-directory _lock DIR=requirements \
		FLAGS="$(if $(PACKAGE),--upgrade-package $(PACKAGE),--upgrade)"

# Recompiles copies of the locks and fails when they differ: a dependency
# changed in pyproject.toml without `make lock`.
# The copy keeps the relative paths, which the files name in their comments.
# Its hash lines are dropped first: uv would keep them as given, so a hash
# edited by hand would pass; this way every hash is fetched again and compared
# (../tools/lock_check.py, the one recipe of the four lock checks). Then
# [build-system] and build.in must pin the same exact hatchling, as the CLI's
# setuptools, so a build from the sdist uses the backend the release was built with.
LOCK_FILES = runtime dev build tools release

lock-check:
	@python3 ../tools/lock_check.py locks \
		--copy pyproject.toml requirements/build.in requirements/tools.in requirements/release.in \
		--lock $(foreach f,$(LOCK_FILES),requirements/$(f).txt) \
		-- $(MAKE) --no-print-directory -f "$(CURDIR)/Makefile" _lock DIR=requirements FLAGS= \
	&& python3 ../tools/lock_check.py pins hatchling pyproject.toml requirements/build.in \
	&& echo "lock-check: requirements/ matches pyproject.toml"

# The tools lock (uv, pip-audit) in an environment of its own, TOOLS_ENV: tools.txt is compiled
# without the hub's pins, so it never shares an environment with them. The one way it is
# installed, in CI too (ci.yml's lock checks, audit.yml): `make tools-env TOOLS_ENV=<dir>`, then
# `make lock-check UV=<dir>/bin/uv` or `<dir>/bin/pip-audit`. Wheels only and nothing resolved,
# as in release-build; --clear empties an environment left from an earlier run. --clear deletes
# whatever the directory holds, so _tools-env-guard first refuses a TOOLS_ENV that exists, is not
# empty and is not a virtual environment (no pyvenv.cfg): a workspace or output directory named
# by mistake is left as it is (tools/test_tools_env.py). A new or empty directory, or an
# environment from an earlier run, goes on.
TOOLS_ENV ?= $(CURDIR)/.tools-env

_tools-env-guard:
	@if [ -e "$(TOOLS_ENV)" ] && [ ! -f "$(TOOLS_ENV)/pyvenv.cfg" ] \
		&& [ -n "$$(ls -A "$(TOOLS_ENV)" 2>/dev/null)" ]; then \
		echo "tools-env: $(TOOLS_ENV) is not empty and not a virtual environment (no pyvenv.cfg);" \
			"refusing to clear it. Name a new or empty directory, or an earlier tools environment." >&2; \
		exit 1; \
	fi

tools-env: _tools-env-guard
	"$(PYTHON)" -m venv --clear "$(TOOLS_ENV)"
	"$(TOOLS_ENV)/bin/python" -m pip install --quiet --require-hashes --no-deps --only-binary :all: \
		-r requirements/tools.txt

_lock:
	$(LOCK) $(FLAGS) pyproject.toml -o $(DIR)/runtime.txt
	$(LOCK) $(FLAGS) pyproject.toml --extra dev -c $(DIR)/runtime.txt -o $(DIR)/dev.txt
	$(LOCK) $(FLAGS) requirements/build.in -c $(DIR)/dev.txt -o $(DIR)/build.txt
	$(LOCK) $(FLAGS) requirements/tools.in -o $(DIR)/tools.txt
	$(LOCK) $(FLAGS) requirements/release.in -c $(DIR)/build.txt -o $(DIR)/release.txt

# The sdist and wheel PyPI gets (release-hub.yml), in ../dist: built in a fresh
# environment that holds only the hashed release lock, without build isolation,
# so no unpinned package reaches them. `release-check` then proves them
# (scripts/check_dist.py): the bundled files, the sdist's rebuild, an install.
BUILD_ENV ?= $(CURDIR)/.release-env

release-build:
	rm -rf "$(BUILD_ENV)" ../dist
	"$(PYTHON)" -m venv "$(BUILD_ENV)"
	"$(BUILD_ENV)/bin/python" -m pip install --quiet --require-hashes --no-deps --only-binary :all: -r requirements/release.txt
	"$(BUILD_ENV)/bin/python" -m build --no-isolation --outdir ../dist
	"$(BUILD_ENV)/bin/python" -m twine check --strict ../dist/*

release-check:
	"$(BUILD_ENV)/bin/python" scripts/check_dist.py ../dist

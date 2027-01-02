PYTHON ?= python3
NODE ?= node

.PHONY: check release-check fixtures shapes skeletons smoke smoke-run starter-configs e2e e2e-steps pseudo lock lock-check

# HTML, JavaScript, CSS and fixture checks, and the e2e harness's own
# judgement of answers, and that ci.yml runs the web job for every file
# check.py reads outside web/, and the shell's files within their budget
# (tools/shell-budget.json); Python standard library only.
check:
	$(PYTHON) tools/check.py
	$(PYTHON) tools/shell_budget.py
	$(PYTHON) tools/test_shell_budget.py
	$(PYTHON) tools/test_e2e_harness.py
	$(PYTHON) tools/test_e2e_steps.py
	$(PYTHON) tools/test_i18n_check.py
	$(PYTHON) tools/test_step_up_check.py
	$(PYTHON) tools/test_hub_lists_check.py
	$(PYTHON) tools/test_vendor_ktw.py
	$(PYTHON) tools/test_ci_paths.py
	$(PYTHON) tools/test_whats_new.py

# Before a release: no translation lacks a key or follows an older English text.
release-check:
	$(PYTHON) tools/check.py --release

# Regenerate fixtures/fixtures.js from fixtures/**/*.json (without fixtures/datasets/),
# fixtures/datasets/datasets.js from fixtures/datasets/*.json, the catalogs' scripts, and
# js/whats-new.js from ../CHANGELOG.md and whats-new.json (tools/whats_new.py).
fixtures:
	$(PYTHON) tools/check.py --write

# Re-record tools/hub-shapes.json, the forms of the hub's answers that check
# compares the fixtures with, after a change to the hub's answers; needs the hub
# installed (HUB_PYTHON: a Python with hub/'s test requirements).
HUB_PYTHON ?= python3
shapes:
	cd ../hub && MAITY_WRITE_SHAPES=1 $(HUB_PYTHON) -m pytest -q -p no:cacheprovider tests/test_web_shapes.py

# Re-record tools/public-skeletons.json, the elements and classes of the public project pages
# the hub stores (hub/src/maity_hub/public_design.py) for tools/public-pages-fixture.json, after
# a change to their design; needs the hub installed, as `shapes`.
skeletons:
	cd ../hub && MAITY_WRITE_SKELETONS=1 $(HUB_PYTHON) -m pytest -q -p no:cacheprovider tests/test_public_skeletons.py

# Behaviour smoke test against a DOM shim; needs a node binary, no packages.
# It runs in one of the account's run slots (../tools/run_slot.sh, at most two
# smoke or PostgreSQL runs at a time). `make smoke SLOT=` runs it without one, only for a
# machine where nothing else runs tests; where the slot directory cannot be written, the
# script warns and runs it without a slot by itself.
SLOT ?= ../tools/run_slot.sh

smoke:
	$(SLOT) $(MAKE) --no-print-directory smoke-run

smoke-run:
	$(NODE) tools/smoke.js .
	$(NODE) tools/notifications-stream.js .
	$(NODE) tools/landing-js.js

# The Runners view's starter configurations through `maity-runner check`;
# needs node, bash and maity-runner (Python 3.11+) from cli/runner/.
starter-configs:
	$(PYTHON) tools/starter_configs.py

# Every route in headless Chromium with a pseudo catalog: what carries no mark is a text
# outside the catalog. Needs Playwright, no hub. STRICT=1 fails on any.
pseudo:
	$(PYTHON) tools/pseudo_run.py $(if $(STRICT),--strict)

# Headless Chromium against a real hub; needs maity-hub, maity and Playwright
# for Python (README.md, "Browser end-to-end test").
e2e:
	$(PYTHON) tools/e2e.py $(if $(ARTIFACTS),--artifacts $(ARTIFACTS))

# The e2e steps as they run, each with its order key, read from e2e.py without Playwright:
# a new step takes a free key between its neighbours (tools/e2e_steps.py).
e2e-steps:
	@$(PYTHON) tools/test_e2e_steps.py --list

# Playwright for the e2e and pseudo runs, pinned with hashes in requirements/e2e.txt
# (ci.yml, web-e2e): `make lock` after changing requirements/e2e.in, with the uv that
# hub/requirements/tools.txt pins. It is compiled with the hub's runtime pins as constraints,
# because CI installs it into the hub's environment. `lock-check` recompiles a copy without
# its hashes, so every hash is fetched again and compared (../tools/lock_check.py, the one recipe
# of the four lock checks). Python 3.12, the hub's: the lock goes into the hub's environment.
UV ?= uv
LOCK = $(UV) pip compile --quiet --generate-hashes --universal --python-version 3.12 \
	--custom-compile-command "make -C web lock"

lock:
	$(LOCK) -c ../hub/requirements/runtime.txt requirements/e2e.in -o requirements/e2e.txt

lock-check:
	@$(PYTHON) ../tools/lock_check.py locks \
		--copy requirements/e2e.in ../hub/requirements/runtime.txt --lock requirements/e2e.txt \
		-- $(MAKE) -s --no-print-directory -f "$(CURDIR)/Makefile" lock \
	&& echo "lock-check: requirements/e2e.txt matches e2e.in and the hub's runtime pins"

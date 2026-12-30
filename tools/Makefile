.PHONY: lock lock-check agent-notes agent-notes-check

# The hub's release list with its notes for agents, hub/src/maity_hub/agent_notes.json, from
# ../CHANGELOG.md (agent_notes.py, docs/api.md §5.2 `whats_new`): `agent-notes` writes it after
# a release folds the changelog, `agent-notes-check` fails while it is stale (ci.yml, changelog).
agent-notes:
	python3 agent_notes.py write

agent-notes-check:
	python3 agent_notes.py check

# The docs site's tools, pinned with hashes in requirements/site.txt (pages.yml, ci.yml):
# `make lock` after changing requirements/site.in, with the uv that hub/requirements/tools.txt
# pins. `lock-check` recompiles a copy without its hashes, so every hash is fetched again and
# compared (lock_check.py, the one recipe of the four lock checks). Python 3.11: the oldest the
# tools support, the changelog job's.
UV ?= uv
LOCK = $(UV) pip compile --quiet --generate-hashes --universal --python-version 3.11 \
	--custom-compile-command "make -C tools lock"

lock:
	$(LOCK) requirements/site.in -o requirements/site.txt

lock-check:
	@python3 lock_check.py locks --copy requirements/site.in --lock requirements/site.txt \
		-- $(MAKE) -s --no-print-directory -f "$(CURDIR)/Makefile" lock \
	&& echo "lock-check: requirements/site.txt matches site.in"

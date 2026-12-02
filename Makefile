.PHONY: install
install: ## Install the virtual environment and install the pre-commit hooks
	@if [ ! -d .git ]; then \
		echo "❌ Error: Not a git repository. Run 'git init -b main' first (see README step 1)."; \
		exit 1; \
	fi
	@echo "🚀 Creating virtual environment using uv"
	@uv sync
	@uv run pre-commit install

# Everything idfkit.codegen.generate_stubs writes. Listed once, so the stale check and the new-file
# check below cannot disagree about what is generated.
GENERATED_STUBS := src/idfkit/_generated_types.pyi src/idfkit/document.pyi src/idfkit/versioned.pyi \
	src/idfkit/versioned.py src/idfkit/_loaders.pyi src/idfkit/_read_required.py src/idfkit/_object_types.py \
	src/idfkit/_versioned src/idfkit/_creation

.PHONY: check-stubs
check-stubs: ## Verify generated type stubs are up-to-date
	@echo "🚀 Checking type stub consistency"
	@uv run python -m idfkit.codegen.generate_stubs
	@git diff --exit-code $(GENERATED_STUBS) && \
		test -z "$$(git ls-files --others --exclude-standard $(GENERATED_STUBS))" || \
		(echo "❌ Generated stubs are out of date. Run: uv run python -m idfkit.codegen.generate_stubs" && exit 1)

.PHONY: check-conformance-level
check-conformance-level: ## Verify the exported CONFORMANCE_LEVEL matches the declared one
	@echo "🚀 Checking the exported conformance level against the declaration"
	@uv run python -m idfkit.codegen.generate_conformance
	@git diff --exit-code src/idfkit/_conformance.py || \
		(echo "❌ idfkit.CONFORMANCE_LEVEL is stale against [tool.idfkit.conformance] in pyproject.toml. Run: uv run python -m idfkit.codegen.generate_conformance" && exit 1)

# Where the shared corpus and governance artefacts live. Three gates read out of this checkout at
# the tag pinned in pyproject.toml, never from its working tree: the naming register, the parity
# ledger, and the EPW reserved-value table under checks/.
CONFORMANCE_REPO ?= ../idfkit-conformance

.PHONY: check-epw-sentinels
check-epw-sentinels: ## Verify the generated EPW reserved-value table matches the corpus at the pinned level
# Skips without the corpus, like check-naming and check-parity below and for the same reason: the
# table is read at the pinned conformance tag out of a sibling checkout, and a developer without
# one should not be blocked by a gate that has nothing to read. The enforcement is in
# .github/workflows/conformance.yml, which checks the corpus out at that tag, so CI still blocks.
	@if [ -d "$(CONFORMANCE_REPO)/.git" ]; then \
		echo "🚀 Checking the generated EPW reserved-value table against the corpus"; \
		uv run python -m idfkit.codegen.generate_epw_sentinels --corpus $(CONFORMANCE_REPO); \
		git diff --exit-code src/idfkit/weather/_epw_sentinels.py || \
			(echo "❌ src/idfkit/weather/_epw_sentinels.py is stale against checks/weather-monthly/sentinels.toml. Run: uv run python -m idfkit.codegen.generate_epw_sentinels" && exit 1); \
	else \
		echo "⏭️  Skipping EPW reserved-value table check ($(CONFORMANCE_REPO) not found)"; \
	fi

.PHONY: check-doc-locations
check-doc-locations: ## Verify doc_locations.json is up-to-date (requires idfkit-docs build)
	@if [ -d "../idfkit-docs/dist" ]; then \
		echo "🚀 Checking doc_locations.json consistency"; \
		uv run python -m idfkit.codegen.generate_doc_locations; \
		git diff --exit-code src/idfkit/schemas/doc_locations.json || \
			(echo "❌ doc_locations.json is out of date. Run: uv run python -m idfkit.codegen.generate_doc_locations" && exit 1); \
	else \
		echo "⏭️  Skipping doc_locations check (../idfkit-docs/dist not found)"; \
	fi

.PHONY: check-node-fields
check-node-fields: ## Verify the generated HVAC node-field table matches the bundled schemas
	@echo "🚀 Checking the HVAC node-field table"
	@uv run python -m idfkit.codegen.generate_node_fields
	@git diff --exit-code src/idfkit/hvac/_node_fields.py || \
		(echo "❌ src/idfkit/hvac/_node_fields.py is stale. Run: uv run python -m idfkit.codegen.generate_node_fields" && exit 1)

.PHONY: check-baker
check-baker: ## Verify bundled agent references match their source templates + snippets
	@echo "🚀 Checking agent reference bundle consistency"
	@uv run python -m idfkit.codegen.bake_references
	@git diff --exit-code src/idfkit/.agents/skills/developing-with-idfkit || \
		(echo "❌ Bundled agent references are out of date. Run: uv run python -m idfkit.codegen.bake_references" && exit 1)

.PHONY: check-naming
check-naming: ## Check the public surface against the pinned naming register
	@if [ -d "$(CONFORMANCE_REPO)/.git" ]; then \
		echo "🚀 Checking the public surface against the pinned naming register"; \
		uv run python scripts/check_naming_register.py --conformance-repo $(CONFORMANCE_REPO); \
	else \
		echo "⏭️  Skipping naming register check ($(CONFORMANCE_REPO) not found)"; \
	fi

.PHONY: check-parity
check-parity: ## Check the parity ledger against the exported capability set
	@if [ -d "$(CONFORMANCE_REPO)/.git" ]; then \
		echo "🚀 Checking the parity ledger against the exported capability set"; \
		uv run python scripts/check_parity_ledger.py --conformance-repo $(CONFORMANCE_REPO); \
	else \
		echo "⏭️  Skipping parity ledger check ($(CONFORMANCE_REPO) not found)"; \
	fi

# check-naming and check-parity come after check-stubs on purpose: the naming gate reads the
# generated document.pyi and does not refresh it. The skip above is for a working copy with no
# sibling clone; it never masks a verdict, and CI never takes it, because the naming and parity
# jobs in .github/workflows/conformance.yml check the corpus out themselves and block on the result.
.PHONY: check
check: check-stubs check-conformance-level check-epw-sentinels check-doc-locations check-node-fields check-baker check-naming check-parity ## Run code quality tools.
	@echo "🚀 Checking lock file consistency with 'pyproject.toml'"
	@uv lock --locked
	@echo "🚀 Linting code: Running pre-commit"
	@uv run pre-commit run -a
	@echo "🚀 Static type checking: Running pyright"
	@uv run pyright src/ agent_references/snippets tests/type_checks
	@echo "🚀 Checking for obsolete dependencies: Running deptry"
	@uv run deptry src

# Both run in parallel, one pytest-xdist worker per core. worksteal rather than the default load
# scheduling because a few tests take seconds (stub generation, the full stub verification): idle
# workers take queued tests from busy ones instead of waiting behind them. Measured on 4 cores, that
# cut the run from 120 s to 77 s without coverage and from 212 s to 170 s with it.
# `make test` runs every test, as CI does: the `slow` ones and, where EnergyPlus is installed, the
# `integration` ones. `make test-fast` leaves both out, for the edit-and-rerun loop.
PYTEST_PARALLEL = -n auto --dist worksteal

.PHONY: test
test: ## Test the code with pytest: every test, in parallel, with coverage
	@echo "🚀 Testing code: Running pytest"
	@uv run python -m pytest $(PYTEST_PARALLEL) --cov --cov-config=pyproject.toml --cov-report=xml

.PHONY: test-fast
test-fast: ## Test the code with pytest, without the slow and integration tests or coverage
	@echo "🚀 Testing code: Running pytest without the slow and integration tests"
	@uv run python -m pytest $(PYTEST_PARALLEL) -m "not slow and not integration"

.PHONY: weather-index
weather-index: ## Rebuild the bundled weather station index (requires network; standard library only)
	@echo "🚀 Building weather station index"
	@uv run python scripts/build_weather_index.py

.PHONY: build
build: clean-build ## Build wheel file
	@echo "🚀 Creating wheel file"
	@uvx --from build pyproject-build --installer uv

.PHONY: clean-build
clean-build: ## Clean build artifacts
	@echo "🚀 Removing build artifacts"
	@uv run python -c "import shutil; import os; shutil.rmtree('dist') if os.path.exists('dist') else None"

.PHONY: release-check
release-check: ## Assert the corpus passes at the level this release declares (FR-024)
	@uv run python scripts/check_release_conformance.py --conformance-repo $(CONFORMANCE_REPO)

# release-check is a prerequisite of publish, not an adjacent target, because FR-024 makes the
# declared level a claim the release asserts rather than one a maintainer remembers to verify.
# Unlike check-naming and check-parity above, it does NOT skip when the conformance checkout is
# missing: skipping would publish the claim unexamined, which is the failure the requirement names.
.PHONY: publish
publish: release-check ## Publish a release to PyPI.
	@echo "🚀 Publishing."
	@uvx twine upload --repository-url https://upload.pypi.org/legacy/ dist/*

.PHONY: build-and-publish
build-and-publish: build publish ## Build and publish.

.PHONY: help
help:
	@uv run python -c "import re; \
	[[print(f'\033[36m{m[0]:<20}\033[0m {m[1]}') for m in re.findall(r'^([a-zA-Z_-]+):.*?## (.*)$$', open(makefile).read(), re.M)] for makefile in ('$(MAKEFILE_LIST)').strip().split()]"

.DEFAULT_GOAL := help

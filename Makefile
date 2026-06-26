.PHONY: lint format typecheck

# The tools are installed in the project's uv dev group. --no-sync avoids the
# pre-existing project-build step (the package's configured module path does not
# exist on main); the commands themselves are plain ruff/ty invocations.
lint:
	uv run --no-sync ruff check .

format:
	uv run --no-sync ruff format .

typecheck:
	uv run --no-sync ty check

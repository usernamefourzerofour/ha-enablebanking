# Working on Enable Banking for Home Assistant

This integration extends the upstream Enable Banking component with opt-in local transaction history. Read [TRANSACTIONS.md](TRANSACTIONS.md) for the archive, retention and admin actions.

- Integration code lives in `custom_components/enablebanking/`. Start with `transactions.py` and `transaction_services.py` for archive and export behavior, and `tests/` for examples.
- Preserve compatibility with existing config entries and archives. Keep transaction export and retrieval admin-only; the LLM API is registered with `requires_admin=True`, and only an integration that checks the user itself (ha-mcp-access-control) may hand the tools to others. Use synthetic credentials and transaction data in tests and examples.

Use Python 3.14.2 or newer. From the repository root, run the same checks as CI:

```sh
uv sync --extra dev
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
```

The release check expects the HACS manifest version, `pyproject.toml` version and release tag to match.

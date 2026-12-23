# AGENTS.md

pytmdb searches films on TMDB and harvests its film and TV catalogues.

| Path | Content |
| :--- | :--- |
| `pytmdb/client.py`, `models.py` | Film search |
| `pytmdb/errors.py` | The errors of the search |
| `pytmdb/harvest/` | The two harvestkit sources |
| `pytmdb/transport.py` | Keys, masking, cache |
| `tests/` | Tests |

Setup and tests:

```bash
uv venv
uv pip install --prerelease=allow -e ".[test]"
.venv/bin/pytest -m "not live"
```

Rules:

- No key goes to a log, a cache file or a test.
- Tests and examples use made-up answers and keys.
- Never edit `pytmdb/version.py`.

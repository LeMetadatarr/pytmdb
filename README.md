# pytmdb
<!-- agent-hint
covers: what the package does, install, one example, links
source: pytmdb/__init__.py, pytmdb/client.py, pyproject.toml
generated: no
verify: python ../.github/scripts/check_examples.py
see: docs/index.md
-->

pytmdb searches films on [TMDB](https://www.themoviedb.org/) and collects its film and TV catalogues into JSONL files.

## Install

Python 3.11 or later. The package is not on PyPI.

```bash
git clone https://github.com/LeMetadatarr/pytmdb
cd pytmdb
uv venv
source .venv/bin/activate
uv pip install --prerelease=allow .
```

The extra `hf` installs the Hugging Face publisher. The extra `stealth` installs `unblock_requests`, which the search client then uses: `uv pip install --prerelease=allow ".[hf,stealth]"`.

## Example

Each call needs a TMDB key, see [Keys](docs/keys.md). The key and the answer here are made up. With this key, TMDB refuses the request, and the call raises `AccessDenied`. With a key of yours, it sends one search request. A search that fails raises an error: see [Errors](docs/errors.md).

```python
from pytmdb import TMDBClient

client = TMDBClient(api_key="dummy")
for film in client.search_movie("Made Up"):
    print(film.id, film.title, film.year)
```

```text
1 Made Up 2001
```

## Documentation

| Page | Content |
| :--- | :--- |
| [Index](docs/index.md) | The reading order |
| [Keys](docs/keys.md) | Which key, and where it goes |
| [Search films](docs/client.md) | `TMDBClient`, its results and its cache |
| [Errors](docs/errors.md) | What a failed search raises |
| [Harvest](docs/harvest.md) | The two catalogue sources |
| [Dataset](docs/dataset.md) | The fields of the rows |

## Terms

You are responsible for the terms of TMDB, which ask for attribution.

## Licence

Apache-2.0.

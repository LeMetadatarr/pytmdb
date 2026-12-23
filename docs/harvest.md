# Harvest
<!-- agent-hint
covers: tmdb_movies, tmdb_tv, command, resume, publishing
source: pytmdb/harvest/__init__.py, pytmdb/harvest/tmdb_movies.py, pytmdb/harvest/tmdb_tv.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: dataset.md
-->

Two sources of [harvestkit](https://github.com/LeMetadatarr/harvestkit) read the TMDB lists year by year.

| Source | List | First year |
| :--- | :--- | :--- |
| `tmdb_movies` | `/discover/movie`, without adult films | 1888 |
| `tmdb_tv` | `/discover/tv`, series with a first air date | 1920 |

Each year goes to the present one. TMDB gives at most 500 pages for one query, and the harvest stops there in each year. So a year with more than 10,000 titles is not whole: the least popular ones are missing, and the manifest still says complete. A request follows the last one after 0.25 seconds. The harvest uses the [stealth extra](client.md#the-stealth-extra) as the search does. It does not use the [HTTP cache](client.md#cache), so `--refresh` asks TMDB again.

```bash
pytmdb-harvest --list
TMDB_API_KEY=xxx pytmdb-harvest tmdb_movies --output datasets
TMDB_API_KEY=xxx pytmdb-harvest tmdb_tv --output datasets
```

A run that stops continues from its checkpoint. The other options are those of harvestkit, see its [documentation](https://github.com/LeMetadatarr/harvestkit/tree/dev/docs). Without a key, TMDB refuses the first request, and the run stops with an error after four tries.

A complete harvest fetches nothing more. Use `--refresh` to collect new titles and new ratings. Without `--output`, the files go to `~/.cache/metadatarr/scrapers`.

## From Python

The key and the answer here are made up. With a key of yours, this code sends one request to TMDB and prints the number of films on that page. A refused key raises an error after four tries, in about one minute. `limit=1` stops after the page that gives the first row.

```python
import os
from pathlib import Path
from pytmdb.harvest.tmdb_movies import TMDBMoviesSource

os.environ["TMDB_API_KEY"] = "dummy"
print(TMDBMoviesSource(delay=0).run(Path("out"), limit=1))
```

```text
1
```

## Publish

`python -m harvestkit.publish --name tmdb_movies --output datasets --license ID` publishes a file. It needs the extra `hf`, and you choose the licence.

---
[← Prev](errors.md) · [Home](index.md) · [Next →](dataset.md)

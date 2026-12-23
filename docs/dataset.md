# Dataset
<!-- agent-hint
covers: fields of tmdb_movies and tmdb_tv rows
source: pytmdb/harvest/tmdb_movies.py, pytmdb/harvest/tmdb_tv.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: harvest.md
-->

A harvest writes one JSON object on each line, in `tmdb_movies.jsonl` or `tmdb_tv.jsonl`. The titles, names and overviews are asked for in English.

## Both files

| Field | Type | Content |
| :--- | :--- | :--- |
| `tmdb_id` | integer | TMDB id |
| `original_language` | string or null | Language code |
| `genres` | list of strings | Genre names. An unknown genre id stays as text |
| `vote_average` | number or null | Average rating |
| `vote_count` | integer or null | Number of ratings |
| `popularity` | number or null | TMDB score |
| `overview` | string | At most 500 characters, can be empty |
| `poster_path` | string or null | Path of the poster |
| `entity_type` | string | `film` or `tv_series` |

## `tmdb_movies` only

| Field | Type | Content |
| :--- | :--- | :--- |
| `title` | string or null | Title |
| `original_title` | string or null | Original title |
| `release_date` | string or null | `YYYY-MM-DD` |
| `adult` | boolean | Adult flag |

## `tmdb_tv` only

| Field | Type | Content |
| :--- | :--- | :--- |
| `name` | string or null | Name |
| `original_name` | string or null | Original name |
| `first_air_date` | string or null | `YYYY-MM-DD` |
| `origin_country` | list of strings | Country codes |

---
[← Prev](harvest.md) · [Home](index.md)

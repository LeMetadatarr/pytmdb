# Keys
<!-- agent-hint
covers: TMDB_API_KEY, v3 key, v4 token, logs
source: pytmdb/transport.py, pytmdb/client.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: client.md
-->

You get a key in the API settings of your TMDB account. Set `TMDB_API_KEY`, or give `api_key=` to `TMDBClient`. The harvest reads only the variable.

| Kind | How pytmdb knows it | Where it goes |
| :--- | :--- | :--- |
| v4 read access token | Starts with `eyJ` and has two dots | The `Authorization: Bearer` header |
| v3 key | Any other value | The `api_key` parameter of the address |

TMDB takes a v3 key only in the address. Use a v4 token to keep the key out of addresses.

The `urllib3` debug log shows a v3 key as `api_key=***`. An [error of the search](errors.md) holds no key in its text, its traceback or its pickle. A `requests` error of the harvest shows the address with the key masked, but its `request.url` and `__context__` can still hold the key.

---
[← Prev](index.md) · [Home](index.md) · [Next →](client.md)

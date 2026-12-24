# replay-lite
A SQLite replay database for Pokemon Showdown, run via a simple Flask API. Hooks into the following forks:
- [CCC200/pokemon-showdown](https://github.com/CCC200/pokemon-showdown)
- [CCC200/pokemon-showdown-client](https://github.com/CCC200/pokemon-showdown-client)

## Run
```
python -m pip install -r requirements.txt
python -m flask --app app run --host 127.0.0.1 --port 5000
```
`secret.txt` is created on first run (or set `REPLAY_LITE_SECRET`). Optional: `REPLAY_LITE_DB` (default `replays.db`), `REPLAY_LITE_MAX_CONTENT_LENGTH`.

## Configure
- Server: set `replaylite` `{ url, secret }` in the server config.
- Client API: set `replayLite: { url, secret }` in `config/apiserver.mjs`.
- Legacy PHP viewer: copy `replay-lite.example.inc.php` to `config/replay-lite.inc.php` in the client repo and set `url` and `secret`.

## Endpoints
Except for `/`, endpoints require `X-Replay-Lite-Secret: <secret>`. `/upload` also accepts `secret` in the JSON body.
- `POST /upload`, `GET /view/<id>`, `POST /viewcount`
- `GET /recent`, `GET /search`, `GET /batch`
- `POST /edit` (`{ id, private }`; private 0 public, 1 private, 2 hidden, 3 deleted)

Replays are stored under their base id; private links use `<id>-<password>pw`.

## Tests
```
python -m pip install -r requirements-dev.txt
python -m pytest
```

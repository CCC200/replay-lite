"""Replay-lite: SQLite replay backend for Pokemon Showdown."""
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from functools import wraps

from flask import Flask, abort, g, request

import config

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, 'replays.db')
SCHEMA_PATH = os.path.join(BASE_DIR, 'db', 'replays.sql')
REPLAY_ID_RE = re.compile(r'^[A-Za-z0-9-]{1,255}$')
PASSWORD_RE = re.compile(r'^[A-Za-z0-9]{1,64}$')
PASSWORD_CHARS = '0123456789abcdefghijklmnopqrstuvwxyz'
DEFAULT_MAX_CONTENT_LENGTH = 16 * 1024 * 1024
SECRET_HEADER = 'X-Replay-Lite-Secret'


def to_id(value):
    return re.sub(r'[^a-z0-9]', '', str(value or '').lower())


def split_password_suffix(fullid):
    if isinstance(fullid, str) and fullid.endswith('pw'):
        dashpos = fullid.rfind('-')
        if dashpos > 0:
            return fullid[:dashpos], fullid[dashpos + 1:-2]
    return fullid, None


def normalize_players(players):
    if isinstance(players, list):
        return [str(player) for player in players]
    if isinstance(players, str) and players:
        return [player[1:] if player.startswith('!') else player for player in players.split(',')]
    return []


def parse_replay_data(raw):
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode('utf-8')
    if isinstance(raw, str):
        value = json.loads(raw)
    elif isinstance(raw, dict):
        value = raw
    else:
        raise ValueError('Replay data must be an object')
    if not isinstance(value, dict):
        raise ValueError('Replay data must be an object')
    return value


def serialize_replay(data):
    return json.dumps(data)


def connect_db(db_path):
    conn = sqlite3.connect(db_path)
    conn.execute('PRAGMA busy_timeout = 5000;')
    conn.execute('PRAGMA synchronous = NORMAL;')
    return conn


def migrate_replay_keys(conn):
    """Normalize legacy full-id keys (id-passwordpw) to base replay ids."""
    rows = conn.execute('SELECT replay_id, replay_data FROM replays').fetchall()
    winners = {}
    valid_stored_ids = []
    needs_migration = False

    for stored_id, raw in rows:
        try:
            data = parse_replay_data(raw)
        except (TypeError, ValueError):
            continue
        data_id = data.get('id')
        base_id = data_id if isinstance(data_id, str) and REPLAY_ID_RE.match(data_id) else split_password_suffix(stored_id)[0]
        if not isinstance(base_id, str) or not REPLAY_ID_RE.match(base_id):
            continue
        valid_stored_ids.append(stored_id)
        serialized = raw.decode('utf-8') if isinstance(raw, (bytes, bytearray)) else str(raw)
        if data.get('id') != base_id:
            data['id'] = base_id
            serialized = serialize_replay(data)
            needs_migration = True
        if stored_id != base_id:
            needs_migration = True
        try:
            uploadtime = int(data.get('uploadtime') or 0)
        except (TypeError, ValueError):
            uploadtime = 0
        existing = winners.get(base_id)
        if existing is None:
            winners[base_id] = (serialized, uploadtime)
        else:
            needs_migration = True
            if uploadtime > existing[1]:
                winners[base_id] = (serialized, uploadtime)

    if not needs_migration:
        return
    for stored_id in valid_stored_ids:
        conn.execute('DELETE FROM replays WHERE replay_id = ?', (stored_id,))
    for base_id, (serialized, _) in winners.items():
        conn.execute(
            'INSERT OR REPLACE INTO replays(replay_id, replay_data) VALUES(?, ?)',
            (base_id, serialized),
        )


def init_db(db_path):
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = connect_db(db_path)
    try:
        conn.execute('PRAGMA journal_mode=WAL;')
        with open(SCHEMA_PATH) as schema_file:
            conn.executescript(schema_file.read())
        migrate_replay_keys(conn)
        conn.commit()
    finally:
        conn.close()


def generate_password(length=31):
    return ''.join(secrets.choice(PASSWORD_CHARS) for _ in range(length))


def save_replay(conn, replay_id, data):
    conn.execute(
        'INSERT INTO replays(replay_id, replay_data) VALUES(?, ?) '
        'ON CONFLICT(replay_id) DO UPDATE SET replay_data = excluded.replay_data',
        (replay_id, serialize_replay(data)),
    )


def load_replay(conn, fullid):
    """Load a replay by full id (`id` or `id-{password}pw`)."""
    if not isinstance(fullid, str) or not REPLAY_ID_RE.match(fullid):
        return None
    base_id, provided_password = split_password_suffix(fullid)
    row = conn.execute(
        'SELECT replay_data FROM replays WHERE replay_id = ?', (base_id,),
    ).fetchone()
    if not row:
        return None
    try:
        data = parse_replay_data(row[0])
    except (TypeError, ValueError) as error:
        print(f'DB ERROR: {error}')
        abort(500)
    stored_password = data.get('password') or None
    if stored_password:
        if not provided_password or not hmac.compare_digest(
            provided_password.encode('utf-8'), stored_password.encode('utf-8'),
        ):
            return None
    elif provided_password:
        return None
    try:
        private = int(data.get('private') or 0)
    except (TypeError, ValueError):
        private = 0
    if private == 3:
        return None
    return base_id, data


def load_replay_by_id(conn, replay_id, allow_deleted=False):
    if not isinstance(replay_id, str) or not REPLAY_ID_RE.match(replay_id):
        return None
    row = conn.execute(
        'SELECT replay_data FROM replays WHERE replay_id = ?', (replay_id,),
    ).fetchone()
    if not row:
        return None
    try:
        data = parse_replay_data(row[0])
    except (TypeError, ValueError) as error:
        print(f'DB ERROR: {error}')
        abort(500)
    try:
        private = int(data.get('private') or 0)
    except (TypeError, ValueError):
        private = 0
    if private == 3 and not allow_deleted:
        return None
    return replay_id, data


def replay_metadata(data, include_password=False):
    players = normalize_players(data.get('players'))
    rating = data.get('rating')
    if rating is None or rating == '':
        rating = None
    else:
        try:
            rating = int(rating)
        except (TypeError, ValueError):
            rating = None
    try:
        private = int(data.get('private') or 0)
    except (TypeError, ValueError):
        private = 0
    try:
        views = int(data.get('views') or 0)
    except (TypeError, ValueError):
        views = 0
    password = data.get('password') or None
    if private == 1 and not password:
        private = 2
    result = {
        'id': str(data.get('id') or ''),
        'format': str(data.get('format') or ''),
        'formatid': str(data.get('formatid') or to_id(data.get('format'))),
        'players': players,
        'uploadtime': int(data.get('uploadtime') or 0),
        'views': views,
        'rating': rating,
        'private': private,
    }
    if include_password:
        result['password'] = password
    return result


def parse_int_param(value, default=None):
    if value is None or value == '':
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def validate_upload(body):
    replay_id = body.get('replay_id')
    if not isinstance(replay_id, str) or not REPLAY_ID_RE.match(replay_id):
        abort(400)
    raw = body.get('replay_data')
    try:
        data = parse_replay_data(raw)
    except (TypeError, ValueError):
        abort(400)
    data_id = data.get('id')
    if not isinstance(data_id, str) or not data_id:
        data_id = split_password_suffix(replay_id)[0]
    if not isinstance(data_id, str) or not REPLAY_ID_RE.match(data_id):
        abort(400)
    data['id'] = data_id

    log = data.get('log')
    if not isinstance(log, str):
        abort(400)
    for field in ('format', 'formatid'):
        value = data.get(field, '')
        if value is None:
            data[field] = ''
        elif not isinstance(value, str):
            abort(400)
    if 'players' in data and not isinstance(data['players'], (list, str)):
        abort(400)

    password = data.get('password')
    if password is not None:
        if not isinstance(password, str) or (password and not PASSWORD_RE.match(password)):
            abort(400)
        if not password:
            data['password'] = None
            password = None

    try:
        private = int(data.get('private') or 0)
    except (TypeError, ValueError):
        abort(400)
    if private not in (0, 1, 2, 3, 10):
        abort(400)
    data['private'] = private

    for field in ('uploadtime', 'views'):
        try:
            data[field] = int(data.get(field) or 0)
        except (TypeError, ValueError):
            abort(400)
    rating = data.get('rating')
    if rating in (None, ''):
        data['rating'] = None
    else:
        try:
            data['rating'] = int(rating)
        except (TypeError, ValueError):
            abort(400)
    if 'inputlog' in data and data['inputlog'] is not None and not isinstance(data['inputlog'], str):
        abort(400)

    expected_fullid = data_id + (f'-{password}pw' if password else '')
    if replay_id != expected_fullid:
        abort(400)
    return data_id, data


def create_app(db_path=None, secret=None, max_content_length=None):
    app = Flask(__name__)
    app.config['REPLAY_LITE_DB'] = db_path or os.environ.get('REPLAY_LITE_DB') or DEFAULT_DB_PATH
    app.config['MAX_CONTENT_LENGTH'] = (
        max_content_length or
        int(os.environ.get('REPLAY_LITE_MAX_CONTENT_LENGTH', DEFAULT_MAX_CONTENT_LENGTH))
    )

    if secret is None:
        secret = os.environ.get('REPLAY_LITE_SECRET')
    if secret is None:
        if not config.secret:
            config.set_secret()
        secret = config.secret
    app.config['REPLAY_LITE_SECRET'] = secret
    init_db(app.config['REPLAY_LITE_DB'])

    def request_json():
        if not hasattr(g, 'json_body'):
            g.json_body = request.get_json(silent=True)
        return g.json_body

    def provided_secret():
        header = request.headers.get(SECRET_HEADER)
        if header is not None:
            return header
        if request.method == 'POST':
            body = request_json()
            if isinstance(body, dict):
                return body.get('secret')
        return None

    def require_secret(handler):
        @wraps(handler)
        def wrapped(*args, **kwargs):
            expected = str(app.config.get('REPLAY_LITE_SECRET') or '')
            provided = str(provided_secret() or '')
            if not expected or not hmac.compare_digest(
                provided.encode('utf-8'), expected.encode('utf-8'),
            ):
                abort(403)
            return handler(*args, **kwargs)
        return wrapped

    def json_body():
        body = request_json()
        if not isinstance(body, dict):
            abort(400)
        return body

    def json_error(error):
        code = getattr(error, 'code', 500) or 500
        message = getattr(error, 'description', None) or 'Internal Server Error'
        return {'error': message}, code

    for code in (400, 403, 404, 413, 500):
        app.register_error_handler(code, json_error)

    @app.before_request
    def open_connection():
        g.conn = connect_db(app.config['REPLAY_LITE_DB'])

    @app.teardown_request
    def close_connection(exception=None):
        conn = getattr(g, 'conn', None)
        if conn is not None:
            conn.close()

    @app.get('/')
    def main():
        return '', 200

    @app.get('/view/<replay_id>')
    @require_secret
    def view_replay(replay_id):
        found = load_replay(g.conn, replay_id)
        if not found:
            abort(404)
        _, data = found
        return {'data': data}, 200

    @app.post('/upload')
    @require_secret
    def upload_replay():
        body = json_body()
        replay_id, data = validate_upload(body)
        try:
            save_replay(g.conn, replay_id, data)
            g.conn.commit()
        except sqlite3.Error as error:
            print(f'DB ERROR: {error}')
            abort(500)
        return '', 200

    @app.post('/viewcount')
    @require_secret
    def viewcount():
        body = json_body()
        replay_id = body.get('replay_id') or body.get('id')
        if not isinstance(replay_id, str) or not REPLAY_ID_RE.match(replay_id):
            abort(400)
        found = load_replay(g.conn, replay_id)
        if not found:
            abort(404)
        base_id, data = found
        try:
            views = int(data.get('views') or 0) + 1
        except (TypeError, ValueError):
            views = 1
        data['views'] = views
        try:
            save_replay(g.conn, base_id, data)
            g.conn.commit()
        except sqlite3.Error as error:
            print(f'DB ERROR: {error}')
            abort(500)
        return {'views': views}, 200

    def load_all_replays(conn):
        rows = conn.execute('SELECT replay_data FROM replays').fetchall()
        replays = []
        for (raw,) in rows:
            try:
                replays.append(parse_replay_data(raw))
            except (TypeError, ValueError) as error:
                print(f'DB ERROR: {error}')
        return replays

    def full_search(term):
        patterns = str(term).split(',')
        if len(patterns) not in (1, 2):
            return []
        cutoff = int(time.time()) - 60 * 60
        results = []
        for data in load_all_replays(g.conn):
            try:
                private = int(data.get('private') or 0)
                uploadtime = int(data.get('uploadtime') or 0)
            except (TypeError, ValueError):
                continue
            if private != 0 or uploadtime <= cutoff:
                continue
            log = data.get('log')
            if not isinstance(log, str) or not all(pattern in log for pattern in patterns):
                continue
            results.append(replay_metadata(data))
        results.sort(key=lambda result: (-result['uploadtime'], result['id']))
        return results[:50]

    @app.get('/recent')
    @require_secret
    def recent():
        before = parse_int_param(request.args.get('before'))
        if request.args.get('before') not in (None, '') and before is None:
            abort(400)
        results = []
        for data in load_all_replays(g.conn):
            try:
                private = int(data.get('private') or 0)
            except (TypeError, ValueError):
                private = 0
            if private != 0:
                continue
            metadata = replay_metadata(data)
            if before is not None and metadata['uploadtime'] > before:
                continue
            results.append(metadata)
        results.sort(key=lambda result: (-result['uploadtime'], result['id']))
        return {'data': results[:51]}, 200

    @app.get('/search')
    @require_secret
    def search():
        contains = request.args.get('contains')
        if contains is not None:
            return {'data': full_search(contains)}, 200

        page = parse_int_param(request.args.get('page', '1'), 1)
        if page is None or page < 1:
            abort(400)
        if page > 100:
            return {'data': []}, 200
        before = parse_int_param(request.args.get('before'))
        if request.args.get('before') not in (None, '') and before is None:
            abort(400)
        sort = request.args.get('sort') or 'date'
        if sort not in ('date', 'rating'):
            abort(400)
        usernames = []
        for key in ('username', 'user', 'username2', 'user2'):
            value = request.args.get(key)
            if value:
                usernames.extend(to_id(name) for name in value.split(','))
        usernames = [username for username in usernames if username]
        if len(usernames) > 2:
            abort(400)
        format_id = to_id(request.args.get('format'))
        is_private = str(request.args.get('private') or '').lower() in ('1', 'true', 'yes')

        results = []
        for data in load_all_replays(g.conn):
            try:
                private = int(data.get('private') or 0)
            except (TypeError, ValueError):
                private = 0
            if is_private:
                if private not in (1, 2):
                    continue
            elif private != 0:
                continue
            if format_id and to_id(data.get('formatid') or data.get('format')) != format_id:
                continue
            if usernames:
                player_ids = {to_id(player) for player in normalize_players(data.get('players'))}
                if not all(username in player_ids for username in usernames):
                    continue
            metadata = replay_metadata(data, include_password=is_private)
            if before is not None and metadata['uploadtime'] >= before:
                continue
            results.append(metadata)

        if sort == 'rating':
            results.sort(key=lambda result: (
                -(result['rating'] if isinstance(result['rating'], (int, float)) else -1),
                -result['uploadtime'], result['id'],
            ))
        else:
            results.sort(key=lambda result: (-result['uploadtime'], result['id']))
        start = 50 * (page - 1)
        return {'data': results[start:start + 51]}, 200

    @app.get('/batch')
    @require_secret
    def batch():
        ids = [item for item in (request.args.get('ids') or '').split(',') if item]
        if len(ids) > 51:
            abort(400)
        results = []
        for raw_id in ids:
            base_id, _ = split_password_suffix(raw_id)
            found = load_replay_by_id(g.conn, base_id)
            if not found:
                continue
            _, data = found
            try:
                private = int(data.get('private') or 0)
            except (TypeError, ValueError):
                private = 0
            if private != 0:
                continue
            metadata = replay_metadata(data)
            metadata['log'] = str(data.get('log') or '')
            results.append(metadata)
        return {'data': results}, 200

    @app.post('/edit')
    @require_secret
    def edit_replay():
        body = json_body()
        replay_id = body.get('id') or body.get('replay_id')
        if not isinstance(replay_id, str) or not replay_id:
            abort(400)
        replay_id, _ = split_password_suffix(replay_id)
        if not REPLAY_ID_RE.match(replay_id):
            abort(400)
        try:
            private_value = int(body.get('private'))
        except (TypeError, ValueError):
            abort(400)
        if private_value not in (0, 1, 2, 3):
            abort(400)
        found = load_replay_by_id(g.conn, replay_id, allow_deleted=True)
        if not found:
            abort(404)
        base_id, data = found
        current_password = data.get('password') or None
        if private_value == 0:
            new_private, new_password = 0, None
        elif private_value == 1:
            new_private, new_password = 1, current_password or generate_password()
        elif private_value == 2:
            new_private, new_password = 1, None
        else:
            new_private, new_password = 3, None
        data['private'] = new_private
        data['password'] = new_password
        try:
            save_replay(g.conn, base_id, data)
            g.conn.commit()
        except sqlite3.Error as error:
            print(f'DB ERROR: {error}')
            abort(500)
        normalized_private = 2 if new_private == 1 and not new_password else new_private
        return {
            'data': {
                'id': base_id,
                'private': normalized_private,
                'password': new_password,
            },
        }, 200

    return app


app = create_app()

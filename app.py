from flask import Flask, g, request, abort
import sqlite3, config, json

app = Flask(__name__)

@app.before_request
def init():
    if request.method == 'POST':
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or body.get('secret') != config.secret:
            abort(403)
    conn = sqlite3.connect('replays.db')
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    g.conn = conn

@app.teardown_request
def close(exception=None):
    if hasattr(g, 'conn'):
        conn:sqlite3.Connection = getattr(g, 'conn')
        conn.close()

@app.get('/')
def main():
    return '', 200

@app.get('/view/<replay_id>')
def view_replay(replay_id):
    conn:sqlite3.Connection = getattr(g, 'conn')
    res = conn.execute("SELECT replay_data FROM replays WHERE replay_id = ?", (replay_id,))
    data = res.fetchone()
    if not data:
        abort(404)
    try:
        replay_data = json.loads(data[0])
    except (TypeError, ValueError) as e:
        print(f'DB ERROR: {e}')
        abort(500)
    return { 'data': replay_data }, 200

@app.post('/upload')
def upload_replay():
    body = request.get_json(silent=True) or {}
    replay_id = body.get('replay_id')
    replay_data = body.get('replay_data')
    if not replay_id or not replay_data:
        abort(400)
    if not isinstance(replay_data, str):
        replay_data = json.dumps(replay_data)
    conn:sqlite3.Connection = getattr(g, 'conn')
    try:
        conn.execute(
            "INSERT INTO replays(replay_id, replay_data) VALUES(?, ?) "
            "ON CONFLICT(replay_id) DO UPDATE SET replay_data = excluded.replay_data",
            (replay_id, replay_data),
        )
        conn.commit()
    except sqlite3.Error as e:
        print(f'DB ERROR: {e}')
        abort(500)
    return '', 200

# db setup
f = open('db/replays.sql')
sql = f.read()
f.close()
conn = sqlite3.connect('replays.db')
try:
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(sql)
except (sqlite3.Error, sqlite3.ProgrammingError) as e:
    print(f'DB ERROR: {e}')
conn.close()

config.set_secret()

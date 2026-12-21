from flask import Flask, g, request, abort
from markupsafe import escape
import sqlite3, config, json

app = Flask(__name__)

@app.before_request
def init():
    if request.method == 'POST':
        if request.json.get('secret') != config.secret:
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
    res = conn.execute(f"SELECT replay_data FROM replays WHERE replay_id='{escape(replay_id)}'")
    data = res.fetchone()
    if not data:
        abort(400)
    return { 'data': json.loads(data[0]) }, 200

@app.post('/upload')
def upload_replay():
    replay_id = request.json.get('replay_id')
    replay_data = request.json.get('replay_data')
    if not replay_id or not replay_data:
        abort(401)
    conn:sqlite3.Connection = getattr(g, 'conn')
    try:
        conn.execute("INSERT INTO replays(replay_id, replay_data) VALUES(?,?)", (replay_id, replay_data))
        conn.commit()
    except:
        abort(400)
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

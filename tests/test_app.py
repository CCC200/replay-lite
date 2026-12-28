import json
import sqlite3
import time

import pytest

import app as app_module

SECRET = 'test-secret'
AUTH = {app_module.SECRET_HEADER: SECRET}


@pytest.fixture
def app(tmp_path):
    return app_module.create_app(
        db_path=str(tmp_path / 'replays.db'),
        secret=SECRET,
    )


@pytest.fixture
def client(app):
    return app.test_client()


def make_replay(replay_id='gen9ou-100', **overrides):
    data = {
        'id': replay_id,
        'format': '[Gen 9] OU',
        'formatid': 'gen9ou',
        'players': ['Alice', 'Bob'],
        'log': '|j|Alice\n|j|Bob\n|tier|[Gen 9] OU\n|start',
        'inputlog': '>start {}',
        'uploadtime': 1700000000,
        'views': 0,
        'rating': 1200,
        'private': 0,
        'password': None,
    }
    data.update(overrides)
    return data


def fullid_for(data):
    return data['id'] + (f"-{data['password']}pw" if data.get('password') else '')


def upload(client, data, replay_id=None, secret=SECRET, use_header=True):
    body = {'replay_id': replay_id or fullid_for(data), 'replay_data': data}
    headers = {}
    if use_header:
        headers[app_module.SECRET_HEADER] = secret
    else:
        body['secret'] = secret
    return client.post('/upload', json=body, headers=headers)


def get(client, path, secret=SECRET):
    headers = {app_module.SECRET_HEADER: secret} if secret is not None else {}
    return client.get(path, headers=headers)


def post(client, path, body, secret=SECRET):
    headers = {app_module.SECRET_HEADER: secret} if secret is not None else {}
    return client.post(path, json=body, headers=headers)


def test_health_is_public(client):
    assert client.get('/').status_code == 200


def test_view_requires_secret_and_accepts_body_secret_for_upload(client):
    replay = make_replay('gen9ou-101')
    assert upload(client, replay, use_header=False).status_code == 200

    response = client.get('/view/gen9ou-101')
    assert response.status_code == 403
    assert 'error' in response.get_json()
    assert get(client, '/view/gen9ou-101', secret='wrong').status_code == 403

    response = get(client, '/view/gen9ou-101')
    assert response.status_code == 200
    assert response.get_json()['data']['id'] == 'gen9ou-101'

    missing = get(client, '/view/nope-101')
    assert missing.status_code == 404
    assert 'error' in missing.get_json()


def test_private_replay_requires_fullid_password(client):
    replay = make_replay('gen9ou-102', private=1, password='hunter2')
    assert upload(client, replay).status_code == 200

    assert get(client, '/view/gen9ou-102').status_code == 404
    assert get(client, '/view/gen9ou-102-wrongpw').status_code == 404
    assert get(client, '/view/gen9ou-102-hunter2pw').status_code == 200
    assert get(client, '/view/gen9ou-102-hunter2pw-x').status_code == 404

    public = make_replay('gen9ou-103')
    assert upload(client, public).status_code == 200
    assert get(client, '/view/gen9ou-103-fakepw').status_code == 404
    assert get(client, '/view/gen9ou-103').status_code == 200


def test_upload_validation(client):
    replay = make_replay('gen9ou-104')
    assert post(client, '/upload', {'replay_id': 'gen9ou-104', 'replay_data': replay}, secret='bad').status_code == 403
    assert post(client, '/upload', {'replay_id': 'gen9ou-104', 'replay_data': replay}, secret=None).status_code == 403
    assert upload(client, replay, replay_id='bad id').status_code == 400
    assert upload(client, replay, replay_id='gen9ou-999').status_code == 400
    assert upload(client, make_replay('gen9ou-104', log=3)).status_code == 400
    assert upload(client, make_replay('gen9ou-104', private=9)).status_code == 400
    assert upload(client, make_replay('gen9ou-104', password='bad-password')).status_code == 400
    assert upload(client, make_replay('gen9ou-104', rating='high')).status_code == 400
    assert upload(client, make_replay('gen9ou-104', players={'not': 'valid'})).status_code == 400
    assert upload(client, make_replay('gen9ou-104', inputlog=5)).status_code == 400

    assert upload(client, make_replay('gen9ou-104', log='old')).status_code == 200
    assert upload(client, make_replay('gen9ou-104', log='new')).status_code == 200
    assert get(client, '/view/gen9ou-104').get_json()['data']['log'] == 'new'


def test_upload_max_content_length(tmp_path):
    small_app = app_module.create_app(
        db_path=str(tmp_path / 'replays.db'), secret=SECRET, max_content_length=200,
    )
    client = small_app.test_client()
    response = upload(client, make_replay('gen9ou-105', log='x' * 500))
    assert response.status_code == 413
    assert 'error' in response.get_json()


def test_viewcount(client):
    replay = make_replay('gen9ou-106', views=2)
    assert upload(client, replay).status_code == 200
    assert post(client, '/viewcount', {'replay_id': 'gen9ou-106'}).get_json() == {'views': 3}
    assert get(client, '/view/gen9ou-106').get_json()['data']['views'] == 3
    assert post(client, '/viewcount', {'replay_id': 'gen9ou-106'}).get_json() == {'views': 4}
    assert post(client, '/viewcount', {'replay_id': 'gen9ou-106'}, secret=None).status_code == 403
    assert post(client, '/viewcount', {'replay_id': 'bad id'}).status_code == 400
    assert post(client, '/viewcount', {'replay_id': 'missing-1'}).status_code == 404

    private = make_replay('gen9ou-107', private=1, password='hunter2')
    assert upload(client, private).status_code == 200
    assert post(client, '/viewcount', {'replay_id': 'gen9ou-107'}).status_code == 404
    assert post(client, '/viewcount', {'replay_id': 'gen9ou-107-hunter2pw'}).get_json() == {'views': 1}

    deleted = make_replay('gen9ou-108')
    assert upload(client, deleted).status_code == 200
    assert post(client, '/edit', {'id': 'gen9ou-108', 'private': 3}).status_code == 200
    assert post(client, '/viewcount', {'replay_id': 'gen9ou-108'}).status_code == 404


def test_recent_filters_sorts_and_before(client):
    assert get(client, '/recent', secret=None).status_code == 403
    assert upload(client, make_replay('gen9ou-201', uploadtime=300)).status_code == 200
    assert upload(client, make_replay('gen9ou-202', uploadtime=100)).status_code == 200
    assert upload(client, make_replay('gen9ou-203', uploadtime=200)).status_code == 200
    assert upload(client, make_replay('gen9ou-204', uploadtime=400, private=1, password='hunter2')).status_code == 200
    assert upload(client, make_replay('gen9ou-205', uploadtime=500)).status_code == 200
    assert post(client, '/edit', {'id': 'gen9ou-205', 'private': 3}).status_code == 200

    results = get(client, '/recent').get_json()['data']
    assert [result['id'] for result in results] == ['gen9ou-201', 'gen9ou-203', 'gen9ou-202']
    assert all(result['private'] == 0 for result in results)
    assert 'password' not in results[0]

    before = get(client, '/recent?before=200').get_json()['data']
    assert [result['id'] for result in before] == ['gen9ou-203', 'gen9ou-202']
    assert get(client, '/recent?before=nope').status_code == 400


def test_list_metadata_includes_views(client):
    assert upload(client, make_replay('gen9ou-801', views=5, uploadtime=100)).status_code == 200
    assert upload(client, make_replay('gen9ou-802', views=0, uploadtime=200)).status_code == 200

    recent = get(client, '/recent').get_json()['data']
    assert [(result['id'], result['views']) for result in recent] == [
        ('gen9ou-802', 0),
        ('gen9ou-801', 5),
    ]

    assert post(client, '/viewcount', {'replay_id': 'gen9ou-801'}).get_json() == {'views': 6}
    searched = get(client, '/search?format=gen9ou&username=alice').get_json()['data']
    assert {result['id']: result['views'] for result in searched}['gen9ou-801'] == 6


def test_auto_hidden_replays_are_unlisted(client):
    assert upload(client, make_replay('gen9ou-206', private=10, uploadtime=600)).status_code == 200
    assert get(client, '/view/gen9ou-206').status_code == 200
    assert all(result['id'] != 'gen9ou-206' for result in get(client, '/recent').get_json()['data'])
    assert all(result['id'] != 'gen9ou-206' for result in get(client, '/search').get_json()['data'])
    assert all(result['id'] != 'gen9ou-206' for result in get(client, '/search?private=1').get_json()['data'])
    assert get(client, '/batch?ids=gen9ou-206').get_json()['data'] == []


def test_search_filters_sorts_and_paginates(client):
    assert upload(client, make_replay('gen9ou-301', players=['Alice', 'Bob'], uploadtime=300, rating=1200)).status_code == 200
    assert upload(client, make_replay('gen9ou-302', players=['Alice', 'Cara'], uploadtime=200, rating=1500)).status_code == 200
    assert upload(client, make_replay('gen9randombattle-303', format='[Gen 9] Random Battle', formatid='gen9randombattle', players=['Bob', 'Dan'], uploadtime=100, rating=1100)).status_code == 200
    assert upload(client, make_replay('gen9ou-304', players=['Alice', 'Bob'], uploadtime=400, private=1, password='hunter2')).status_code == 200
    assert upload(client, make_replay('gen9ou-305', uploadtime=500)).status_code == 200
    assert post(client, '/edit', {'id': 'gen9ou-305', 'private': 3}).status_code == 200

    assert get(client, '/search', secret=None).status_code == 403
    assert get(client, '/search?page=0').status_code == 400
    assert get(client, '/search?before=nope').status_code == 400
    assert get(client, '/search?sort=bad').status_code == 400
    assert get(client, '/search?username=a,b,c').status_code == 400
    assert get(client, '/search?page=101').get_json()['data'] == []

    by_format = get(client, '/search?format=gen9ou').get_json()['data']
    assert [result['id'] for result in by_format] == ['gen9ou-301', 'gen9ou-302']

    by_rating = get(client, '/search?format=gen9ou&sort=rating').get_json()['data']
    assert [result['id'] for result in by_rating] == ['gen9ou-302', 'gen9ou-301']

    by_user = get(client, '/search?username=alice').get_json()['data']
    assert [result['id'] for result in by_user] == ['gen9ou-301', 'gen9ou-302']

    both_users = get(client, '/search?username=alice&username2=bob').get_json()['data']
    assert [result['id'] for result in both_users] == ['gen9ou-301']

    by_format_random = get(client, '/search?format=gen9randombattle').get_json()['data']
    assert [result['id'] for result in by_format_random] == ['gen9randombattle-303']

    before = get(client, '/search?before=300').get_json()['data']
    assert [result['id'] for result in before] == ['gen9ou-302', 'gen9randombattle-303']

    private = get(client, '/search?private=1').get_json()['data']
    assert [result['id'] for result in private] == ['gen9ou-304']
    assert private[0]['password'] == 'hunter2'

    assert all(result['id'] != 'gen9ou-304' for result in get(client, '/search').get_json()['data'])


def test_full_search(client):
    now = int(time.time())
    assert upload(client, make_replay(
        'gen9ou-401', uploadtime=now - 100, log='|j|Alice\n|move|p1a|Special Move|p2a',
    )).status_code == 200
    assert upload(client, make_replay(
        'gen9ou-402', uploadtime=now, log='|j|Alice\n|move|p1a|Special Move|p2a\n|move|p2a|Other|p1a',
    )).status_code == 200
    assert upload(client, make_replay(
        'gen9ou-403', uploadtime=now - 7200, log='|move|p1a|Special Move|p2a',
    )).status_code == 200
    assert upload(client, make_replay(
        'gen9ou-404', uploadtime=now, private=1, password='hunter2',
        log='|move|p1a|Special Move|p2a',
    )).status_code == 200

    results = get(client, '/search?contains=Special Move').get_json()['data']
    assert [result['id'] for result in results] == ['gen9ou-402', 'gen9ou-401']
    assert get(client, '/search?contains=Special Move,Other').get_json()['data'][0]['id'] == 'gen9ou-402'
    assert get(client, '/search?contains=a,b,c').get_json()['data'] == []


def test_batch(client):
    assert get(client, '/batch?ids=gen9ou-501', secret=None).status_code == 403
    assert upload(client, make_replay('gen9ou-501', log='one')).status_code == 200
    assert upload(client, make_replay('gen9ou-502', log='two')).status_code == 200
    assert upload(client, make_replay('gen9ou-503', private=1, password='hunter2')).status_code == 200
    assert upload(client, make_replay('gen9ou-504')).status_code == 200
    assert post(client, '/edit', {'id': 'gen9ou-504', 'private': 3}).status_code == 200

    results = get(client, '/batch?ids=gen9ou-501,gen9ou-502,gen9ou-503,gen9ou-504,missing').get_json()['data']
    assert [result['id'] for result in results] == ['gen9ou-501', 'gen9ou-502']
    assert results[0]['log'] == 'one'
    assert get(client, '/batch?ids=' + ','.join(f'id-{i}' for i in range(52))).status_code == 400


def test_edit_privacy_lifecycle(client):
    assert post(client, '/edit', {'id': 'gen9ou-701', 'private': 1}, secret=None).status_code == 403
    assert upload(client, make_replay('gen9ou-701')).status_code == 200
    assert post(client, '/edit', {'id': 'gen9ou-701', 'private': 9}).status_code == 400
    assert post(client, '/edit', {'id': 'missing-701', 'private': 1}).status_code == 404

    private = post(client, '/edit', {'id': 'gen9ou-701', 'private': 1})
    assert private.status_code == 200
    password = private.get_json()['data']['password']
    assert len(password) == 31
    assert password.isalnum() and password.islower()
    assert get(client, '/view/gen9ou-701').status_code == 404
    viewed = get(client, f'/view/gen9ou-701-{password}pw')
    assert viewed.status_code == 200
    assert viewed.get_json()['data']['private'] == 1

    same = post(client, '/edit', {'id': 'gen9ou-701', 'private': 1}).get_json()['data']
    assert same['password'] == password

    no_password = post(client, '/edit', {'id': 'gen9ou-701', 'private': 2}).get_json()['data']
    assert no_password == {'id': 'gen9ou-701', 'private': 2, 'password': None}
    assert get(client, '/view/gen9ou-701').status_code == 200
    assert get(client, f'/view/gen9ou-701-{password}pw').status_code == 404

    public = post(client, '/edit', {'id': 'gen9ou-701', 'private': 0}).get_json()['data']
    assert public == {'id': 'gen9ou-701', 'private': 0, 'password': None}
    assert get(client, '/view/gen9ou-701').status_code == 200

    deleted = post(client, '/edit', {'id': 'gen9ou-701', 'private': 3}).get_json()['data']
    assert deleted == {'id': 'gen9ou-701', 'private': 3, 'password': None}
    assert get(client, '/view/gen9ou-701').status_code == 404
    assert get(client, '/recent').get_json()['data'] == []
    assert get(client, '/search').get_json()['data'] == []
    assert get(client, '/batch?ids=gen9ou-701').get_json()['data'] == []

    restored = post(client, '/edit', {'id': 'gen9ou-701', 'private': 0})
    assert restored.status_code == 200
    assert get(client, '/view/gen9ou-701').status_code == 200


def test_migration_from_fullid_keys(tmp_path):
    db_path = str(tmp_path / 'legacy.db')
    conn = sqlite3.connect(db_path)
    conn.executescript(
        'CREATE TABLE replays(replay_id VARCHAR(255) PRIMARY KEY, replay_data BLOB NOT NULL);'
    )
    rows = {
        'gen9ou-601-hunter2pw': make_replay('gen9ou-601', private=1, password='hunter2', uploadtime=100),
        'gen9ou-602': make_replay('gen9ou-602', uploadtime=100),
        'gen9ou-603-oldpw': make_replay('gen9ou-603', private=1, password='old', uploadtime=100),
        'gen9ou-603': make_replay('gen9ou-603', uploadtime=200, log='newer'),
    }
    for key, data in rows.items():
        conn.execute('INSERT INTO replays(replay_id, replay_data) VALUES(?, ?)', (key, json.dumps(data)))
    conn.execute('INSERT INTO replays(replay_id, replay_data) VALUES(?, ?)', ('bad-json', 'not-json'))
    conn.commit()
    conn.close()

    migrated_app = app_module.create_app(db_path=db_path, secret=SECRET)
    client = migrated_app.test_client()

    keys = {
        row[0]
        for row in sqlite3.connect(db_path).execute('SELECT replay_id FROM replays').fetchall()
    }
    assert keys == {'gen9ou-601', 'gen9ou-602', 'gen9ou-603', 'bad-json'}

    assert get(client, '/view/gen9ou-601').status_code == 404
    assert get(client, '/view/gen9ou-601-hunter2pw').status_code == 200
    assert get(client, '/view/gen9ou-602').status_code == 200
    winner = get(client, '/view/gen9ou-603').get_json()['data']
    assert winner['log'] == 'newer'
    assert get(client, '/view/gen9ou-603-oldpw').status_code == 404




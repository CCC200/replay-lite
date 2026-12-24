import os, uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
secret = ''

def set_secret(path=None):
    global secret
    path = path or os.environ.get('REPLAY_LITE_SECRET_FILE') or os.path.join(BASE_DIR, 'secret.txt')
    if os.path.isfile(path):
        with open(path) as f:
            secret = f.read().strip()
    else:
        secret = str(uuid.uuid4())
        with open(path, 'w') as f:
            f.write(secret)

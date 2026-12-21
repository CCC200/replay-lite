import os, uuid

secret = ''

def set_secret():
    global secret
    if os.path.isfile('secret.txt'):
        with open('secret.txt') as f:
            secret = f.read().strip()
    else:
        secret = str(uuid.uuid4())
        with open('secret.txt', 'w') as f:
            f.write(secret)

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Avoid touching the real replays.db/secret.txt when importing app.
os.environ.setdefault('REPLAY_LITE_SECRET', 'test-secret')
os.environ.setdefault(
    'REPLAY_LITE_DB',
    str(Path(tempfile.mkdtemp(prefix='replay-lite-import-')) / 'replays.db'),
)

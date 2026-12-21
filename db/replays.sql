CREATE TABLE IF NOT EXISTS replays(
    replay_id VARCHAR(255) PRIMARY KEY,
    replay_data BLOB NOT NULL
);

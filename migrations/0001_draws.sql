CREATE TABLE IF NOT EXISTS groups (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    passcode_hash TEXT NOT NULL,
    setup_hash TEXT NOT NULL,
    draw TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS openings (
    group_id TEXT NOT NULL REFERENCES groups(id),
    player_id TEXT NOT NULL,
    pin_hash TEXT,
    PRIMARY KEY (group_id, player_id)
);

CREATE TABLE IF NOT EXISTS attempts (
    scope TEXT PRIMARY KEY,
    failures INTEGER NOT NULL,
    until_time INTEGER NOT NULL
);

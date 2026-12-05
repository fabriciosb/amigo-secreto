CREATE TABLE organizers (
    id TEXT PRIMARY KEY,
    login TEXT NOT NULL UNIQUE,
    password_hash TEXT,
    revision TEXT NOT NULL
);
INSERT INTO organizers VALUES ('main', 'admin', NULL, '1');

ALTER TABLE openings RENAME TO previous_openings;
ALTER TABLE groups RENAME TO previous_groups;
CREATE TABLE groups (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'main' REFERENCES organizers(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    passcode_hash TEXT NOT NULL,
    setup_hash TEXT NOT NULL,
    draw TEXT NOT NULL,
    UNIQUE(owner_id, name_key)
);
INSERT INTO groups(id,name,name_key,passcode_hash,setup_hash,draw)
    SELECT id,name,name_key,passcode_hash,setup_hash,draw FROM previous_groups;
CREATE TABLE openings (
    group_id TEXT NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    player_id TEXT NOT NULL,
    pin_hash TEXT,
    PRIMARY KEY(group_id, player_id)
);
INSERT INTO openings SELECT group_id,player_id,pin_hash FROM previous_openings;
DROP TABLE previous_openings;
DROP TABLE previous_groups;

CREATE TRIGGER clear_group_attempts AFTER DELETE ON groups BEGIN
    DELETE FROM attempts WHERE scope = 'group/' || OLD.id OR scope GLOB 'pin/' || OLD.id || '/*';
END;
CREATE TRIGGER clear_organizer_attempts AFTER DELETE ON organizers BEGIN
    DELETE FROM attempts WHERE scope = 'organizer/' || OLD.id;
END;

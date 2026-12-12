"""Peewee migrations -- 040_fork_event_notes.py.

Creates the event notes table, which holds a person's notes and tags for a
tracked object. It is separate from the event table so the event maintainer,
which rewrites event rows while an object is tracked, never overwrites them.
"""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "eventnote" ('
        '"event_id" VARCHAR(30) NOT NULL PRIMARY KEY, '
        '"camera" VARCHAR(20) NOT NULL, '
        "\"notes\" TEXT NOT NULL DEFAULT '', "
        "\"tags\" TEXT NOT NULL DEFAULT '[]', "
        '"updated_by" VARCHAR(100), '
        '"updated_at" DATETIME NOT NULL)'
    )
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "eventnote_camera" ON "eventnote" ("camera")'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP TABLE IF EXISTS "eventnote"')

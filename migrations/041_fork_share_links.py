"""Peewee migrations -- 041_fork_share_links.py.

Creates the share link table, which holds expiring public links to one
recorded clip. The id is the random token that appears in the link.
"""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "sharelink" ('
        '"id" VARCHAR(64) NOT NULL PRIMARY KEY, '
        '"camera" VARCHAR(20) NOT NULL, '
        '"start_time" DATETIME NOT NULL, '
        '"end_time" DATETIME NOT NULL, '
        "\"title\" VARCHAR(100) NOT NULL DEFAULT '', "
        '"created_by" VARCHAR(100), '
        '"created_at" DATETIME NOT NULL, '
        '"expires_at" DATETIME NOT NULL, '
        '"views" INTEGER NOT NULL DEFAULT 0)'
    )
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "sharelink_camera" ON "sharelink" ("camera")'
    )
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "sharelink_expires_at" '
        'ON "sharelink" ("expires_at")'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP TABLE IF EXISTS "sharelink"')

"""Peewee migrations -- 044_fork_plate_zoom.py.

Creates the plate zoom table: one row per PTZ close-up of a stopped car.
Times are stored as epoch seconds, like the event table.
"""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "platezoom" ('
        '"id" VARCHAR(40) NOT NULL PRIMARY KEY, '
        '"camera" VARCHAR(20) NOT NULL, '
        '"event_id" VARCHAR(30) NOT NULL, '
        '"label" VARCHAR(32) NOT NULL, '
        '"time" DATETIME NOT NULL, '
        '"status" VARCHAR(20) NOT NULL, '
        '"plate" VARCHAR(32), '
        '"confidence" REAL NOT NULL DEFAULT 0, '
        "\"candidates\" JSON NOT NULL DEFAULT '[]', "
        '"zoom" REAL NOT NULL DEFAULT 1, '
        '"plate_width" INTEGER NOT NULL DEFAULT 0, '
        "\"snapshot\" VARCHAR(255) NOT NULL DEFAULT '')"
    )
    for column in ("camera", "event_id", "time"):
        migrator.sql(
            f'CREATE INDEX IF NOT EXISTS "platezoom_{column}" '
            f'ON "platezoom" ("{column}")'
        )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP TABLE IF EXISTS "platezoom"')

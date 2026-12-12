"""Peewee migrations -- 043_fork_property_map.py.

Creates the property map layout table, the cross-camera link table, and the
located sound table. Times are stored as epoch seconds, like the event table.
"""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "propertymap" ('
        '"id" VARCHAR(20) NOT NULL PRIMARY KEY, '
        "\"layout\" JSON NOT NULL DEFAULT '{}', "
        "\"image\" VARCHAR(255) NOT NULL DEFAULT '', "
        '"updated_at" DATETIME NOT NULL)'
    )
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "crosscameralink" ('
        '"id" VARCHAR(40) NOT NULL PRIMARY KEY, '
        '"identity" VARCHAR(40) NOT NULL, '
        '"label" VARCHAR(32) NOT NULL, '
        '"from_camera" VARCHAR(20) NOT NULL, '
        '"from_object" VARCHAR(30) NOT NULL, '
        '"to_camera" VARCHAR(20) NOT NULL, '
        '"to_object" VARCHAR(30) NOT NULL, '
        '"gap" REAL NOT NULL DEFAULT 0, '
        '"score" REAL NOT NULL DEFAULT 0, '
        "\"reasons\" JSON NOT NULL DEFAULT '[]', "
        '"time" DATETIME NOT NULL)'
    )
    for column in ("identity", "from_object", "to_object", "time"):
        migrator.sql(
            f'CREATE INDEX IF NOT EXISTS "crosscameralink_{column}" '
            f'ON "crosscameralink" ("{column}")'
        )
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "soundlocation" ('
        '"id" VARCHAR(40) NOT NULL PRIMARY KEY, '
        '"label" VARCHAR(64) NOT NULL, '
        '"start_time" DATETIME NOT NULL, '
        '"end_time" DATETIME NOT NULL, '
        "\"levels\" JSON NOT NULL DEFAULT '{}', "
        '"loudest_camera" VARCHAR(20) NOT NULL, '
        '"x" REAL, '
        '"y" REAL, '
        '"radius" REAL)'
    )
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "soundlocation_start_time" '
        'ON "soundlocation" ("start_time")'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP TABLE IF EXISTS "propertymap"')
    migrator.sql('DROP TABLE IF EXISTS "crosscameralink"')
    migrator.sql('DROP TABLE IF EXISTS "soundlocation"')

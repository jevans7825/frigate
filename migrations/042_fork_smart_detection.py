"""Peewee migrations -- 042_fork_smart_detection.py.

Creates the zone occupancy history table and the left behind and taken away
alert table. Times are stored as epoch seconds, like the event table.
"""

import peewee as pw

SQL = pw.SQL


def migrate(migrator, database, fake=False, **kwargs):
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "zoneoccupancy" ('
        '"id" INTEGER NOT NULL PRIMARY KEY, '
        '"camera" VARCHAR(20) NOT NULL, '
        '"zone" VARCHAR(64) NOT NULL, '
        '"label" VARCHAR(32) NOT NULL, '
        '"bucket" DATETIME NOT NULL, '
        '"max_count" INTEGER NOT NULL DEFAULT 0, '
        '"avg_count" REAL NOT NULL DEFAULT 0)'
    )
    migrator.sql(
        'CREATE UNIQUE INDEX IF NOT EXISTS "zoneoccupancy_camera_zone_label_bucket" '
        'ON "zoneoccupancy" ("camera", "zone", "label", "bucket")'
    )
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "zoneoccupancy_bucket" ON "zoneoccupancy" ("bucket")'
    )
    migrator.sql(
        'CREATE TABLE IF NOT EXISTS "smartalert" ('
        '"id" VARCHAR(40) NOT NULL PRIMARY KEY, '
        '"camera" VARCHAR(20) NOT NULL, '
        '"kind" VARCHAR(20) NOT NULL, '
        '"label" VARCHAR(32) NOT NULL, '
        '"object_id" VARCHAR(30) NOT NULL, '
        "\"zones\" JSON NOT NULL DEFAULT '[]', "
        "\"box\" JSON NOT NULL DEFAULT '[]', "
        '"time" DATETIME NOT NULL, '
        "\"snapshot\" VARCHAR(255) NOT NULL DEFAULT '', "
        '"acknowledged" INTEGER NOT NULL DEFAULT 0)'
    )
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "smartalert_camera" ON "smartalert" ("camera")'
    )
    migrator.sql(
        'CREATE INDEX IF NOT EXISTS "smartalert_time" ON "smartalert" ("time")'
    )


def rollback(migrator, database, fake=False, **kwargs):
    migrator.sql('DROP TABLE IF EXISTS "zoneoccupancy"')
    migrator.sql('DROP TABLE IF EXISTS "smartalert"')

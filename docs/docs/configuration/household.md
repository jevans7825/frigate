---
id: household
title: Household helpers
---

Household helpers are additions in this fork. They watch camera health and help with everyday jobs around the house. Every helper is optional and off by default except camera offline alerts.

Alerts use the existing pieces of Frigate:

- **Push notifications** go to people who have [notifications](notifications.md) turned on for the camera involved.
- **Notices** for offline and tampered cameras appear on the System page and clear themselves when the camera recovers.
- **MQTT** gets a retained state topic for each helper, listed below, for Home Assistant automations.

## Camera offline alerts

Frigate reports a camera offline once it has sent no video for `timeout` seconds, and reports it back online when video returns, with how long it was gone. A camera that is disabled is not reported.

```yaml
household:
  camera_offline:
    enabled: true
    timeout: 60
    # leave empty to watch every enabled camera
    cameras: []
```

MQTT: `frigate/<camera>/connection` is `online` or `offline`.

## Tamper alerts

Tamper checks compare each camera's view with a reference view it saved while the camera looked healthy. A camera can be reported as:

- **covered**: the picture suddenly went flat and featureless, as with a hand, a bag, or spray paint. A view that darkens slowly at dusk is not reported.
- **moved**: the edges in the picture no longer line up with the reference, so the camera points somewhere else.
- **out of focus**: the picture is much less sharp than the reference, as with a smeared, fogged, or wet lens.

Day (color) and night (infrared) views keep separate references. A healthy view replaces its reference every `reference_age` hours, so slow changes like seasons do not cause alerts. Tamper checks need detection on for the camera, because they use the detect stream's frames.

```yaml
household:
  tamper:
    enabled: true
    # leave empty to check every enabled camera except PTZ cameras
    cameras: []
    check_interval: 30
    # consecutive failed checks before an alert
    confirm_checks: 3
    covered_threshold: 8.0
    moved_threshold: 0.45
    blur_ratio: 0.35
    reference_age: 24
```

PTZ cameras move on purpose, so they are only checked when listed by name. If you move a camera on purpose, clear its alert and save a new reference with `POST /api/household/tamper/<camera>/reset`.

MQTT: `frigate/<camera>/tamper` is `ok`, or the current signs such as `moved` or `covered,blurred`.

## Mail's here

Draw a zone around your letterbox, then name it here. When someone stays in the zone for `min_time` seconds, Frigate sends a "Mail's here" notification with a snapshot and marks the mail as waiting until someone marks it collected.

```yaml
household:
  mail:
    enabled: true
    camera: front_door
    zone: letterbox
    # add courier labels such as usps or amazon if your model detects them
    labels:
      - person
    min_time: 2
    cooldown: 1800
    # recognized faces that are never a delivery
    ignore_labels_with_sub_label:
      - alex
```

Mark the mail as collected from the wall display, or with `POST /api/household/mail/collected`.

MQTT: `frigate/<camera>/mail` is JSON with `state` set to `delivered` or `empty`, and the time of the last delivery.

## Bin night

Bin night sends a reminder the evening before collection, with a snapshot of the kerb, and repeats it until someone marks the bins as out or `repeat_until` passes. Fortnightly bins need one known collection date in `start_date` so Frigate knows which week is on.

```yaml
household:
  bin_night:
    enabled: true
    camera: driveway
    reminder_time: "19:00"
    repeat_minutes: 60
    repeat_until: "22:00"
    bins:
      - name: Rubbish
        weekday: tuesday
      - name: Recycling
        weekday: tuesday
        every_weeks: 2
        start_date: 2026-12-15
```

Mark the bins as out from the wall display, or with `POST /api/household/bins/out`. Times use the container's time zone, so set `TZ` on the container.

MQTT: `frigate/<camera>/bin_night` is JSON with `state` set to `due`, `done`, or `none`, tonight's bins, and the next collection.

## Wall and tablet display

Open `/wall` on a wall-mounted tablet or spare screen. It shows your cameras full screen with no menus, keeps the screen awake where the browser allows it, and shows a clock. When something moves on a camera, that camera is enlarged until the activity ends. Mail's here and bin night banners appear at the bottom with buttons to clear them.

Options go in the address:

- `/wall?group=outside` shows a camera group instead of the dashboard cameras.
- `/wall?cycle=15` shows one camera at a time, changing every 15 seconds.
- `/wall?spotlight=0` keeps the layout still when something moves.

Touch the screen to show the Exit and full screen buttons.

## Notes and tags on tracked objects

Open any tracked object in Explore to add your own notes and tags, such as `parcel` or `police report`. They are kept apart from AI descriptions, so neither overwrites the other. Tags you have used before are offered as suggestions.

API:

- `GET` and `PUT /api/events/<id>/notes` read and set notes and tags.
- `GET /api/events/notes?tag=parcel` lists tracked objects with a tag, and `search=` finds text in notes.
- `GET /api/events/notes/tags` lists the tags in use.

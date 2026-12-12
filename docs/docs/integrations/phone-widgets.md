---
id: phone-widgets
title: Phone widgets and watch tiles
---

Phone widgets and watch tiles are an addition in this fork. Frigate does not ship its own phone app for them. Instead it announces a set of Home Assistant entities over MQTT discovery, and the Home Assistant companion app draws the widgets, tiles, and complications from those entities. This works on Android, Wear OS, iPhone, and Apple Watch.

## Turning it on

Widgets need MQTT, and Home Assistant needs the MQTT integration connected to the same broker.

```yaml
widgets:
  enabled: true
  # where the Frigate UI is reachable from your phone, so widgets open the right page when tapped
  frigate_url: http://192.168.1.70:5000
```

| Option             | Default           | What it does                                                        |
| ------------------ | ----------------- | ------------------------------------------------------------------- |
| `enabled`          | `false`           | Announce the widget entities.                                       |
| `discovery_prefix` | `homeassistant`   | Home Assistant MQTT discovery prefix.                               |
| `device_name`      | `Frigate widgets` | Name of the Home Assistant device that holds the entities.          |
| `frigate_url`      | none              | Base address for the `url` attribute widgets link to.               |
| `update_interval`  | `5`               | Seconds between state checks. A state is only sent when it changes. |
| `latest_alert`     | `true`            | Publish the newest review alert as a sensor and a picture.          |
| `zone_occupancy`   | `true`            | Publish a count sensor for each zone that smart detection counts.   |

After a restart a **Frigate widgets** device appears in Home Assistant under Settings, Devices and services, MQTT. Frigate uses a second MQTT connection for this, with the client id `<client_id>-widgets`.

## Entities

Entity ids start with your MQTT topic prefix, so a second Frigate instance (for example one with the prefix `frigate-test`) gets its own set, such as `sensor.frigate_test_status`. The table uses the default prefix `frigate`. Entities only appear for features that are turned on.

| Entity                                     | Shows                                                                                           |
| ------------------------------------------ | ----------------------------------------------------------------------------------------------- |
| `sensor.frigate_status`                    | One line for a watch: `All clear`, or a list like `Driveway offline; Mail's here`.              |
| `sensor.frigate_cameras_offline`           | How many cameras are offline, with their names as an attribute.                                 |
| `binary_sensor.frigate_<camera>_online`    | Whether each camera is sending frames.                                                          |
| `sensor.frigate_<camera>_tamper`           | `ok`, or why the camera looks tampered with (`covered`, `moved`, `blurred`).                    |
| `binary_sensor.frigate_mail`               | On when mail has arrived and has not been collected.                                            |
| `sensor.frigate_bin_night`                 | `due`, `done`, or `none`, with the next collection date and bins.                               |
| `sensor.frigate_<camera>_<zone>_occupancy` | How many objects are in the zone, with a count per label.                                       |
| `sensor.frigate_open_alerts`               | Left behind or taken alerts from the last day that nobody has acknowledged.                     |
| `sensor.frigate_latest_alert`              | Text of the newest alert, such as `Person at Driveway`, with its time and a link to the review. |
| `camera.frigate_latest_alert_image`        | Picture of the newest alert.                                                                    |
| `button.frigate_mail_collected`            | Marks the mail as collected.                                                                    |
| `button.frigate_bins_out`                  | Marks the bins as put out.                                                                      |
| `button.frigate_<camera>_tamper_reset`     | Takes a new reference view after a camera was moved on purpose.                                 |

The entities go unavailable when Frigate stops, and come back by themselves when Home Assistant restarts.

## Android phone

Long press the home screen, choose **Widgets**, and pick from the **Home Assistant** widgets:

- **Camera** widget with `camera.frigate_latest_alert_image` for a picture of the newest alert.
- **Entity state** widget with `sensor.frigate_status`, `binary_sensor.frigate_mail`, or an occupancy sensor.
- **Template** widget for a custom summary, for example:

  ```jinja
  {{ states('sensor.frigate_status') }}
  Last: {{ states('sensor.frigate_latest_alert') }}
  ```

- **Button** widget that runs the action `button.press` on `button.frigate_mail_collected` or `button.frigate_bins_out`.

## iPhone

Long press the home screen, tap **Edit**, then **Add widget**, and choose **Home Assistant**. Use a details or template widget for `sensor.frigate_status` and an actions or scripts widget for the buttons. To press a button from a widget, make a small Home Assistant script that calls `button.press` on it.

## Wear OS watch

Add tiles from the watch, then configure them in the Home Assistant app on the phone under Settings, Companion app, Wear OS.

- **Template** tile for the at a glance view. It cannot scroll, so keep it short:

  ```jinja
  {{ states('sensor.frigate_status') }}
  {% if is_state('binary_sensor.frigate_mail', 'on') %}Mail waiting{% endif %}
  {{ states('sensor.frigate_latest_alert') }}
  ```

- **Camera** tile with `camera.frigate_latest_alert_image`.
- **Shortcuts** tile with `button.frigate_mail_collected` and `button.frigate_bins_out`.
- **Entity state** complication on a watch face with `sensor.frigate_cameras_offline` or `sensor.frigate_status`. Pick the entity while editing the watch face on the watch.

## Apple Watch

In the Home Assistant app on the iPhone open Settings, Apple Watch:

- **Complications**: a text complication with a template such as `{{ states('sensor.frigate_status') }}`, or a gauge that shows `{{ states('sensor.frigate_cameras_offline') | int }}` of your cameras offline.
- **Watch items**: add scripts that press `button.frigate_mail_collected` and `button.frigate_bins_out`.

## Notifications

Widgets only show state. For a push to the phone and watch when something happens, use the alerts Frigate already sends, or a Home Assistant automation on these entities, for example on `binary_sensor.frigate_mail` turning on.

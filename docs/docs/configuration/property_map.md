---
id: property_map
title: Property map
---

The property map is an addition in this fork. It puts your cameras on a plan of the property and uses that layout for four things: a live map of what the cameras see, a coverage map with blind spots, following a person from camera to camera, and placing sounds where they came from. Everything is on the **Property map** page (map icon in the sidebar).

## Setting up the map

An admin sets the map up on the **Edit map** tab. The layout is kept in the database, so changes take effect without a restart.

1. **Upload an image**, such as a floor plan, a site plan, or an aerial photo. Without one the map is a blank grid.
2. **Place each camera**: click **Place** next to a camera, then click where it is on the map. Drag it to move it and drag the orange handle to aim it. Set its field of view and how far it sees with the sliders.
3. **Draw walls** that block the view, such as house walls, fences, and hedges. Ending a wall on its first point closes it around a building; the inside of a building is left out of the coverage count.
4. **Draw the outline** of the property so coverage counts only your property.
5. **Set the scale** by clicking both ends of something you know the length of and typing its length in meters. Distances and speeds are then in meters.
6. **Walkways** (optional): tick the pairs of cameras a person can walk straight between. With none ticked, any pair is allowed.
7. **Calibrate** (optional, per camera): pick four or more spots on the ground in the camera picture and the same spots on the map. With calibration a person's place on the map is worked out exactly; without it, it is a rough guess from where they are in the frame.

## Live map

Each tracked object is a dot on the map, colored by label, with its name if face recognition knows it. Click a dot, or **Follow** in the list, to open that camera's live view with Follow (virtual PTZ) already on that object. Orange rings around cameras with audio grow with how loud it is there.

Point at a camera to see a small live picture from it, refreshed every second. Tap or click a camera to keep its preview open beside the map, with a button to open its live view.

## Coverage map

Shows what each camera sees, cut off by walls, and colors the property by how many cameras see each part: red for blind spots, light green for one camera, darker green for two or more. Switch cameras off to see what you would lose without them.

## Cross-camera tracking

Frigate tracks each object within one camera. This links those tracks across cameras: when a person leaves one camera and a person shows up on another soon after, the two are linked if the time and place fit. The score uses:

- how long they were out of view (up to `max_gap` seconds),
- how far apart the two spots are on the map, and whether walking there in that time is believable (`max_speed`, when the map has a scale),
- the walkways you ticked,
- the recognized name, when face recognition named both sightings (different names are never linked).

It does not compare how people look, so two people crossing between the same cameras at the same moment can be mixed up. A wrong link can be split with **Not the same** on the Journeys tab.

**Follow across cameras**: with Follow on in a camera's live view, when the person walks out of view the live view waits for them to show up on another camera and switches to it, still following them. **Journeys** lists everyone followed across cameras with their path on the map; **Play across cameras** opens the multi-angle player with each camera following that person and the camera they are on spotlighted.

```yaml
property_map:
  cross_camera:
    enabled: true
    labels: [person]
    # seconds out of view between cameras
    max_gap: 30
    # meters per second, used when the map has a scale
    max_speed: 4.0
    # 0 to 1
    min_score: 0.5
    retain_days: 30
```

## Sound locator

When cameras with audio detection hear a sound, its loudness at each camera is compared. Sound drops by about 6 dB each time the distance doubles, so the spot whose distances best explain the differences is where it most likely came from. The circle around it shows how sure that is. With one camera, the sound is only placed in front of it. Microphones differ, so each camera has a **Microphone level** offset in Edit map to even them out.

The **Sounds** tab lists the sounds placed on the map; **Listen** opens History at that moment.

```yaml
property_map:
  sound_locator:
    enabled: true
    # seconds around a sound in which other cameras are compared
    window: 2.0
    # repeats closer together than this count as one sound
    merge_gap: 10.0
    retain_days: 30
```

Audio detection must be on for the cameras (`audio.enabled: true`).

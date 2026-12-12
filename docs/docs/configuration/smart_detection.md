---
id: smart_detection
title: Smart detection
---

Smart detection is an addition in this fork. It builds on the objects Frigate already tracks: how many are in each zone, things left behind or taken away, who came to the door, where the pets are, a live view that follows a person, and more than one detection model on a single Coral. Everything except the model sharing appears on the **Insights** page.

## Zone occupancy

Every second, Frigate counts the tracked objects in each zone. The **Zone occupancy** tab shows the live counts and a graph of the most at once and the average for each step of history. Only zones you have drawn are counted, and stationary objects count too, so a parked car stays in the count.

```yaml
smart_detection:
  occupancy:
    enabled: true
    # leave empty to count every label
    labels: [person, car, dog, cat]
    # minutes per point on the graph
    bucket_minutes: 5
    retain_days: 30
```

When no label is picked, the graph adds the labels together, so "most at once" can read a little high if different labels peaked at different moments within one step.

## Left behind and taken away

These alerts watch for two things:

- **Left behind**: an object with one of `left_labels` sits still for `left_after` seconds.
- **Taken away**: an object with one of `taken_labels` that sat still for at least `taken_min_present` seconds disappears and stays gone for `taken_confirm` seconds. If the tracker picks the same object up again in the same place, nothing is sent.

Each alert saves a snapshot with the object outlined, sends a push notification (through the same route as camera monitoring alerts), and appears on the **Left behind** tab, where **View footage** opens History a little before it happened.

```yaml
smart_detection:
  left_behind:
    enabled: true
    # leave empty for every camera
    cameras: [front_door]
    # leave empty to watch the whole frame
    zones: [porch]
    left_labels: [package, backpack, suitcase, handbag]
    left_after: 300
    taken_labels: [package, bicycle, motorcycle]
    taken_min_present: 600
    taken_confirm: 20
    notify: true
```

The labels must be ones your model detects and the camera tracks under `objects.track`. `package` comes from Frigate+ models; the default model can see `backpack`, `suitcase`, `handbag`, `bicycle`, and `motorcycle`. Objects already in view when Frigate starts, or when a camera's detection resumes, are treated as already there and are not reported as left behind.

## Visitor log

The **Visitor log** tab lists the people who came by on a day, newest first. Sightings on any watched camera that start within `merge_gap` seconds of each other count as one visit, so someone walking from the driveway to the door appears once. Names come from face recognition; anyone without one shows as an unknown person, and a switch hides the people you know. Clicking a visit opens it in History.

```yaml
smart_detection:
  visitor_log:
    # leave empty for every camera
    cameras: [front_door, driveway]
    # only people who entered one of these zones; leave empty for anyone in view
    zones: [porch]
    merge_gap: 120
    # hides people walking past
    min_duration: 2
```

The log is built from tracked objects, so it covers as many days as your tracked object retention keeps.

## Pet finder

The **Pet finder** tab shows each pet's card: where it is in view right now, or the camera it was last seen on and how long ago, the cameras it visited in the last 24 hours, and a trail of recent sightings that open in History. With no pets listed it shows any cat or dog. To tell two pets of the same kind apart, train an [object classification](custom_classification/object_classification.md) model that sets the pet's name as the sub label, and use that name as `sub_label`.

```yaml
smart_detection:
  pets:
    - name: Milo
      label: cat
    - name: Rex
      label: dog
      sub_label: Rex
      cameras: [backyard, kitchen]
```

## Virtual PTZ

The single camera live view has a **Follow** button (a target icon) on fixed cameras. With it on, the view zooms in on a person and pans with them, then zooms back out a few seconds after they leave. It is a digital zoom of the stream you are watching, so it looks best on a 4K camera watched over its main stream. The camera's real PTZ, if it has one, is left alone; Follow is hidden on cameras with ONVIF controls.

```yaml
smart_detection:
  virtual_ptz:
    labels: [person]
    # the furthest the view zooms in
    max_zoom: 3
```

## More than one model on a Coral

Frigate already lets each camera pick a detection model: a model has a `scene`, and a camera with `detect.scene` set to that name runs it. Upstream, each device runs one model, so a second model needs a second device. A Coral can hold more than one model, so this fork lets you list a device under `shared_devices`. Frigate then starts one detection process for that device, loads every model that lists it, and runs each camera's frames through that camera's model.

A typical use is a general model for most cameras and a second model for one or two cameras that need different labels, such as a Frigate+ model with `package` for the porch:

```yaml
models:
  - devices: [edgetpu:usb]
  - scene: porch
    devices: [edgetpu:usb]
    path: plus://<your model id>

smart_detection:
  shared_devices: [edgetpu:usb]

cameras:
  front_door:
    detect:
      scene: porch
```

Things to know:

- A model on a shared device must list only that device.
- The Coral switches between the models for each request. Its 8 MB of on-chip memory holds both only if they were compiled together; otherwise each switch reloads a model's weights over USB, which adds a few milliseconds per detection. To compile two models together run `edgetpu_compiler model_a.tflite model_b.tflite` with the uncompiled models.
- Both models share one Coral's time. The **Models** tab on the Insights page (admins only) shows how busy each device is, from its inference speed and its cameras' detection rate, and says whether there is room for more.
- Cameras added while Frigate runs use their own model after a restart; until then they use the first model on the device.
- `cpu` and `openvino:GPU` can already run several models without this setting. The setting is for devices that only one process can open, such as a Coral.

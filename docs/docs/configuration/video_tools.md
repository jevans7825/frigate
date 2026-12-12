---
id: video_tools
title: Video and clip tools
---

Video and clip tools are additions in this fork. They make it quicker to find a moment, look at it closely, and hand it to someone else. Everything works from recordings, so the camera must have [recording](record.md) turned on.

## Instant rewind

The single camera live view has a **Rewind** button next to **History**. Pick 10 seconds, 30 seconds, 1 minute, or 5 minutes, and the recording opens at that moment. Recordings are written in short segments, so the last few seconds before "now" can take a moment to become available.

## Tools in History

The History player has a **Tools** menu with four entries:

- **Enhance this frame** opens the frame on screen. Drag over the area you care about, such as a plate or a face, and choose how much to enlarge it. Frigate crops the main stream frame, reduces noise, enlarges it, lifts contrast, and sharpens it. The options are:
  - **Stack frames** combines nine frames from about two seconds around the moment. Frigate follows the boxed subject from frame to frame, so this works on a passing car as well as a parked one. Frames that are much blurrier than the rest are left out, and the result says how many frames were combined. Combining removes grain and compression blocks, and the small shifts between frames bring back a little real detail.
  - **Straighten** levels a tilted plate or sign. When the plate's outline is visible it is warped flat; otherwise the picture is turned so its edges run level.
  - **AI upscale** enlarges the picture with a small AI model (Real-ESRGAN, bundled with Frigate and run on the CPU). It looks much sharper, but the model draws in detail it expects to see, which may not be what the camera recorded. Results that used it carry a notice and are saved with `_ai` in the file name. Don't rely on them as evidence.
  - **Read plate** reads the text in the boxed area with Frigate's [license plate recognition](license_plate_recognition.md) models, so LPR must be enabled. Each combined frame is read on its own as well as the finished picture, and the reads are put to a vote, letter by letter when needed. It lists the most likely readings with how sure it is. AI upscaling is never used for reading, since it can invent letters.

  Without AI upscale, this is classic image processing: it can't add detail the camera never recorded.
- **Share a clip link** makes a link anyone can open to watch a clip without a Frigate login, until the link expires. See [share links](#share-links).
- **Download evidence pack** downloads a zip for the incident. See [evidence packs](#evidence-packs).
- **Watch all angles** opens the [multi-angle player](#multi-angle-player) at the same moment.

## Share links

A share link plays one clip. The clip is copied to `/media/frigate/clips/share/` when the link is made, so it keeps working even after the original recordings expire, and it is deleted when the link expires or is revoked. Admins see the active links, with view counts, in the share dialog and can revoke them there.

The link points at the address you opened Frigate with. For someone outside your home network to watch it, that address must be reachable from where they are, for example through a reverse proxy. Links are served at `/api/share/<token>` without a login on the authenticated port (8971) as well as the internal one; the random token in the link is what grants access, so only share links with people you trust with that clip.

```yaml
video_tools:
  share_links:
    enabled: true
    # how long a new link lasts when no lifetime is chosen
    default_expiry_hours: 24
    # the longest lifetime a link may be given
    max_expiry_hours: 168
    # the longest clip a link may cover
    max_clip_seconds: 600
```

## Evidence packs

An evidence pack is one zip with:

- `clips/<camera>.mp4`: the video of each camera, copied from the recordings without re-encoding. You can include the same time range from every other camera.
- `snapshots/<id>.jpg`: the best snapshot of each tracked object, with its box and time drawn on.
- `incident.json`: cameras, times (local and Unix), objects, zones, and the notes and tags you added to each tracked object.
- `SHA256SUMS`: a checksum for every file, so the person who receives the pack can confirm nothing changed (`sha256sum -c SHA256SUMS`).
- `README.txt`: what is inside and how to check it.

A pack covers a review item (with a few seconds either side) or one minute around the current moment, up to 30 minutes.

## Multi-angle player

The **Multi-angle** page plays the same moment from several cameras side by side. The camera with the blue border is the main one: use its controls to play, pause, and seek, and the others follow within about a second. Click another camera to make it the main one. Use the camera buttons to add or remove cameras, and **Jump to** to pick a time.

## Audio review

The **Audio review** page shows one camera's day of sound:

- a loudness chart, with the loudest moment in each five minute block (tap a bar to hear it),
- the sounds Frigate recognized, such as speech or barking, which you can filter by sound,
- loud moments above a threshold you set, whether or not Frigate recognized the sound.

Each entry plays as audio only, can be downloaded as an `.m4a` file, or opened in History. Loudness and recognized sounds need [audio detection](audio_detectors.md) turned on for the camera.

## Highlight reels

A highlight reel stitches a few seconds of each review item from one day into a single video. Build one from the **Highlight reels** page, or have Frigate build one for each camera every night. Reels are saved as exports, so they appear on the Exports page.

```yaml
video_tools:
  highlights:
    # build the previous day's reels every night
    auto: false
    # local time to build them
    time: "00:30"
    # leave empty for every camera that records
    cameras: []
    # alert, detection, or both
    severity:
      - alert
    seconds_per_item: 8
    # seconds kept from before each item starts
    pre_roll: 2
    max_items: 60
```

Reels are copied from the recordings without re-encoding, so they are quick to build and use little CPU. Each clip starts on the nearest keyframe, so it can begin a second or two earlier than the review item.

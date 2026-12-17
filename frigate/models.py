from peewee import (
    BlobField,
    BooleanField,
    CharField,
    CompositeKey,
    DateTimeField,
    FloatField,
    ForeignKeyField,
    IntegerField,
    Model,
    TextField,
)
from playhouse.sqlite_ext import JSONField


class Event(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    label = CharField(index=True, max_length=20)
    sub_label = CharField(max_length=100, null=True)
    camera = CharField(index=True, max_length=20)
    start_time = DateTimeField()
    end_time = DateTimeField()
    top_score = (
        FloatField()
    )  # TODO remove when columns can be dropped without rebuilding table
    score = (
        FloatField()
    )  # TODO remove when columns can be dropped without rebuilding table
    false_positive = BooleanField()
    zones = JSONField()
    thumbnail = TextField()
    has_clip = BooleanField(default=True)
    has_snapshot = BooleanField(default=True)
    region = (
        JSONField()
    )  # TODO remove when columns can be dropped without rebuilding table
    box = (
        JSONField()
    )  # TODO remove when columns can be dropped without rebuilding table
    area = (
        IntegerField()
    )  # TODO remove when columns can be dropped without rebuilding table
    ratio = FloatField(
        default=1.0
    )  # TODO remove when columns can be dropped without rebuilding table
    plus_id = CharField(max_length=30)
    model_hash = CharField(max_length=32)
    detector_type = CharField(max_length=32)
    model_type = CharField(max_length=32)
    data = JSONField()  # ex: tracked object box, region, etc.


class Timeline(Model):
    timestamp = DateTimeField()
    camera = CharField(index=True, max_length=20)
    source = CharField(index=True, max_length=20)  # ex: tracked object, audio, external
    source_id = CharField(index=True, max_length=30)
    class_type = CharField(max_length=50)  # ex: entered_zone, audio_heard
    data = JSONField()  # ex: tracked object id, region, box, etc.


class Regions(Model):
    camera = CharField(null=False, primary_key=True, max_length=20)
    grid = JSONField()  # json blob of grid
    last_update = DateTimeField()


class Recordings(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    path = CharField(unique=True)
    start_time = DateTimeField()
    end_time = DateTimeField()
    duration = FloatField()
    motion = IntegerField(null=True)
    objects = IntegerField(null=True)
    dBFS = IntegerField(null=True)
    segment_size = FloatField(default=0)  # this should be stored as MB
    regions = IntegerField(null=True)
    motion_heatmap = JSONField(null=True)  # 16x16 grid, 256 values (0-255)
    keyframes = JSONField(null=True)  # ms offsets; NULL = unprobed (legacy rows)
    stream_type = CharField(default="main", max_length=8)
    has_audio = BooleanField(null=True)  # NULL = unknown (legacy rows)
    audio_rate = IntegerField(null=True)  # Hz; NULL = unknown (legacy rows)
    audio_codec = CharField(null=True, max_length=20)  # NULL = unknown (legacy rows)
    video_codec = CharField(null=True, max_length=20)  # NULL = unknown (legacy rows)
    audio_duration = FloatField(null=True)  # seconds of audio samples; NULL = unknown


class ExportCase(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    name = CharField(index=True, max_length=100)
    description = TextField(null=True)
    created_at = DateTimeField()
    updated_at = DateTimeField()


class Export(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    name = CharField(index=True, max_length=100)
    date = DateTimeField()
    video_path = CharField(unique=True)
    thumb_path = CharField(unique=True)
    in_progress = BooleanField()
    export_case = ForeignKeyField(
        ExportCase,
        null=True,
        backref="exports",
        column_name="export_case_id",
    )
    # peewee adds this accessor for the export_case column at runtime
    export_case_id: str | None


class ReviewSegment(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    start_time = DateTimeField()
    end_time = DateTimeField()
    severity = CharField(max_length=30)  # alert, detection
    thumb_path = CharField(unique=True)
    data = JSONField()  # additional data about detection like list of labels, zone, areas of significant motion


class UserReviewStatus(Model):
    user_id = CharField(max_length=30)
    review_segment = ForeignKeyField(ReviewSegment, backref="user_reviews")
    has_been_reviewed = BooleanField(default=False)

    class Meta:
        indexes = ((("user_id", "review_segment"), True),)


class Previews(Model):
    id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    path = CharField(unique=True)
    start_time = DateTimeField()
    end_time = DateTimeField()
    duration = FloatField()


# Used for temporary table in record/cleanup.py
class RecordingsToDelete(Model):
    id = CharField(null=False, primary_key=False, max_length=30)

    class Meta:
        temporary = True


class User(Model):
    username = CharField(null=False, primary_key=True, max_length=30)
    role = CharField(
        max_length=20,
        default="admin",
    )
    password_hash = CharField(null=False, max_length=120)
    password_changed_at = DateTimeField(null=True)
    notification_tokens = JSONField()

    @classmethod
    def get_allowed_cameras(
        cls, role: str, roles_dict: dict[str, list[str]], all_camera_names: set[str]
    ) -> list[str]:
        if role not in roles_dict:
            return []  # Invalid role grants no access
        allowed = roles_dict[role]
        if not allowed:  # Empty list means all cameras
            return list(all_camera_names)

        return [cam for cam in allowed if cam in all_camera_names]


class Trigger(Model):
    camera = CharField(max_length=20)
    name = CharField()
    type = CharField(max_length=10)
    data = TextField()
    threshold = FloatField()
    model = CharField(max_length=30)
    embedding = BlobField()
    triggering_event_id = CharField(max_length=30)
    last_triggered = DateTimeField()

    class Meta:
        primary_key = CompositeKey("camera", "name")


class Notice(Model):
    id = CharField(null=False, primary_key=True, max_length=150)
    kind = CharField(index=True, max_length=50)
    scope = CharField(max_length=100, null=True)
    params = JSONField()
    first_seen = DateTimeField()
    last_seen = DateTimeField()
    count = IntegerField(default=1)
    # hidden until the next occurrence
    acknowledged_at = DateTimeField(null=True)
    # hidden for good
    muted_at = DateTimeField(null=True)


class NoticeStats(Model):
    kind = CharField(null=False, primary_key=True, max_length=50)
    occurrences = IntegerField(default=0)
    acknowledgements = IntegerField(default=0)
    mutes = IntegerField(default=0)
    first_seen = DateTimeField()
    last_seen = DateTimeField()
    # lifetime counts when the current analytics install ID was created
    reported_occurrences = IntegerField(default=0)
    reported_acknowledgements = IntegerField(default=0)
    reported_mutes = IntegerField(default=0)


class EventNote(Model):
    """A person's notes and tags for a tracked object (fork addition)."""

    event_id = CharField(null=False, primary_key=True, max_length=30)
    camera = CharField(index=True, max_length=20)
    notes = TextField(default="")
    tags = JSONField(default=list)
    updated_by = CharField(max_length=100, null=True)
    updated_at = DateTimeField()


class ShareLink(Model):
    """An expiring public link to one recorded clip (fork addition)."""

    id = CharField(null=False, primary_key=True, max_length=64)
    camera = CharField(index=True, max_length=20)
    start_time = DateTimeField()
    end_time = DateTimeField()
    title = CharField(max_length=100, default="")
    created_by = CharField(max_length=100, null=True)
    created_at = DateTimeField()
    expires_at = DateTimeField(index=True)
    views = IntegerField(default=0)


class ZoneOccupancy(Model):
    """Object counts in one zone over one history step (fork addition)."""

    camera = CharField(max_length=20)
    zone = CharField(max_length=64)
    label = CharField(max_length=32)
    bucket = DateTimeField(index=True)
    max_count = IntegerField(default=0)
    avg_count = FloatField(default=0)

    class Meta:
        indexes = ((("camera", "zone", "label", "bucket"), True),)


class SmartAlert(Model):
    """A left behind or taken away alert (fork addition)."""

    id = CharField(null=False, primary_key=True, max_length=40)
    camera = CharField(index=True, max_length=20)
    kind = CharField(max_length=20)
    label = CharField(max_length=32)
    object_id = CharField(max_length=30)
    zones = JSONField(default=list)
    box = JSONField(default=list)
    time = DateTimeField(index=True)
    snapshot = CharField(max_length=255, default="")
    acknowledged = BooleanField(default=False)


class PropertyMap(Model):
    """The property map layout drawn in the UI (fork addition)."""

    id = CharField(null=False, primary_key=True, max_length=20)
    layout = JSONField(default=dict)
    image = CharField(max_length=255, default="")
    updated_at = DateTimeField()


class CrossCameraLink(Model):
    """One object followed from one camera to the next (fork addition)."""

    id = CharField(null=False, primary_key=True, max_length=40)
    identity = CharField(index=True, max_length=40)
    label = CharField(max_length=32)
    from_camera = CharField(max_length=20)
    from_object = CharField(index=True, max_length=30)
    to_camera = CharField(max_length=20)
    to_object = CharField(index=True, max_length=30)
    gap = FloatField(default=0)
    score = FloatField(default=0)
    reasons = JSONField(default=list)
    time = DateTimeField(index=True)


class SoundLocation(Model):
    """A sound placed on the property map from its loudness at each camera (fork addition)."""

    id = CharField(null=False, primary_key=True, max_length=40)
    label = CharField(max_length=64)
    start_time = DateTimeField(index=True)
    end_time = DateTimeField()
    # camera to its loudest dBFS while the sound was heard
    levels = JSONField(default=dict)
    loudest_camera = CharField(max_length=20)
    x = FloatField(null=True)
    y = FloatField(null=True)
    radius = FloatField(null=True)


class PlateZoom(Model):
    """A PTZ close-up of a stopped car, with its plate read (fork addition)."""

    id = CharField(null=False, primary_key=True, max_length=40)
    camera = CharField(index=True, max_length=20)
    event_id = CharField(index=True, max_length=30)
    label = CharField(max_length=32)
    time = DateTimeField(index=True)
    # read, no_plate, not_read (reading off or busy), or failed
    status = CharField(max_length=20)
    plate = CharField(null=True, max_length=32)
    confidence = FloatField(default=0)
    # the top reads, as [{text, confidence, votes}]
    candidates = JSONField(default=list)
    # optical zoom used, such as 3.5 for 3.5x
    zoom = FloatField(default=1)
    # estimated plate width in the close-up, in pixels
    plate_width = IntegerField(default=0)
    snapshot = CharField(max_length=255, default="")

// fork additions: types for the video tool APIs

export type ShareLink = {
  id: string;
  camera: string;
  start_time: number;
  end_time: number;
  title: string;
  created_by: string | null;
  created_at: number;
  expires_at: number;
  views: number;
  path: string;
};

export type LoudnessPoint = {
  time: number;
  dBFS: number;
};

export type LoudPeriod = {
  start_time: number;
  end_time: number;
  peak: number;
};

export type HeardSound = {
  id: string;
  camera: string;
  start_time: number;
  end_time: number | null;
  severity: string;
  labels: string[];
  objects: string[];
};

export type AudioReviewData = {
  camera: string;
  after: number;
  before: number;
  bucket: number;
  timeline: LoudnessPoint[];
  loud: LoudPeriod[];
  sounds: HeardSound[];
};

export type VideoToolsConfig = {
  share_links: {
    enabled: boolean;
    default_expiry_hours: number;
    max_expiry_hours: number;
    max_clip_seconds: number;
  };
  highlights: {
    auto: boolean;
    time: string;
    cameras: string[];
    severity: string[];
    seconds_per_item: number;
    pre_roll: number;
    max_items: number;
  };
};

// fork additions: types for the property map APIs

export type MapPoint = [number, number];

export type PropertyMapConfig = {
  cross_camera: {
    enabled: boolean;
    labels: string[];
    max_gap: number;
    max_speed: number;
    min_score: number;
    retain_days: number;
  };
  sound_locator: {
    enabled: boolean;
    window: number;
    merge_gap: number;
    retain_days: number;
  };
};

export type CalibrationPair = {
  // x and y as fractions of the camera frame
  frame: MapPoint;
  // x and y in map units
  map: MapPoint;
};

export type CameraPlacement = {
  x: number;
  y: number;
  // degrees clockwise from the top of the map
  direction: number;
  fov: number;
  range: number;
  calibration: CalibrationPair[];
  audio_offset: number;
};

export type MapLayout = {
  width: number;
  height: number;
  meters_per_unit: number | null;
  cameras: Record<string, CameraPlacement>;
  walls: MapPoint[][];
  boundary: MapPoint[];
  links: [string, string][];
};

export type PropertyMapResponse = {
  layout: MapLayout;
  has_image: boolean;
  cameras: Record<string, { audio: boolean; width: number; height: number }>;
  cross_camera: {
    enabled: boolean;
    labels: string[];
    max_gap: number;
    max_speed: number;
    min_score: number;
  };
  sound_locator: { enabled: boolean; window: number; merge_gap: number };
};

export type LiveMapObject = {
  camera: string;
  id: string;
  label: string;
  sub_label: string | null;
  stationary: boolean;
  identity: string | null;
  x: number;
  y: number;
};

export type LocatedSound = {
  id: string;
  label: string;
  start_time: number;
  end_time: number;
  levels: Record<string, number>;
  loudest_camera: string;
  x: number | null;
  y: number | null;
  radius: number | null;
  ongoing?: boolean;
};

export type LiveMap = {
  time: number;
  objects: LiveMapObject[];
  levels: Record<string, number>;
  sounds: LocatedSound[];
};

export type JourneySegment = {
  camera: string;
  event_id: string;
  label: string;
  sub_label: string | null;
  start_time: number;
  end_time: number | null;
  has_snapshot: boolean;
  link_id: string | null;
  gap: number | null;
  score: number | null;
  reasons: string[];
  // map points with their times
  path: [number, number, number][];
};

export type Journey = {
  identity: string;
  label: string;
  names: string[];
  start_time: number;
  end_time: number | null;
  cameras: string[];
  score: number | null;
  segments: JourneySegment[];
};

export type HandoffResponse =
  | { found: false }
  | {
      found: true;
      camera: string;
      object_id: string;
      label: string;
      identity: string;
    };

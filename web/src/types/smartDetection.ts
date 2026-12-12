// fork additions: types for the smart detection APIs and config

export type SmartDetectionConfig = {
  occupancy: {
    enabled: boolean;
    labels: string[];
    bucket_minutes: number;
    retain_days: number;
  };
  left_behind: {
    enabled: boolean;
    cameras: string[];
    zones: string[];
    left_labels: string[];
    left_after: number;
    taken_labels: string[];
    taken_confirm: number;
  };
  visitor_log: {
    cameras: string[];
    zones: string[];
    merge_gap: number;
    min_duration: number;
  };
  pets: { name: string; label: string; sub_label: string | null }[];
  virtual_ptz: {
    labels: string[];
    max_zoom: number;
  };
  shared_devices: string[];
};

export type LiveOccupancy = {
  enabled: boolean;
  labels: string[];
  bucket_minutes: number;
  // camera -> zone -> label -> count
  cameras: Record<string, Record<string, Record<string, number>>>;
};

export type OccupancyPoint = {
  time: number;
  max: number;
  avg: number;
};

export type OccupancyHistory = {
  camera: string;
  zone: string;
  label: string | null;
  bucket_minutes: number;
  points: OccupancyPoint[];
};

export type SmartAlert = {
  id: string;
  camera: string;
  kind: "left_behind" | "taken_away";
  label: string;
  object_id: string;
  zones: string[];
  box: number[];
  time: number;
  snapshot: string;
  acknowledged: boolean;
};

export type Visit = {
  start: number;
  end: number;
  duration: number;
  ongoing: boolean;
  cameras: string[];
  zones: string[];
  names: string[];
  known: boolean;
  event_ids: string[];
  cover_event_id: string;
};

export type VisitorLog = {
  after: number;
  before: number;
  cameras: string[];
  zones: string[];
  visits: Visit[];
};

export type PetSighting = {
  event_id: string;
  camera: string;
  zones: string[];
  start_time: number;
  end_time: number | null;
};

export type PetSummary = {
  name: string;
  label: string;
  sub_label: string | null;
  visible_now: { camera: string; zones: string[] }[];
  last_seen: {
    camera: string;
    zones: string[];
    time: number;
    event_id: string;
  } | null;
  today_by_camera: Record<string, number>;
  recent: PetSighting[];
};

export type PetFinder = {
  configured: boolean;
  pets: PetSummary[];
};

export type FollowObject = {
  id: string;
  label: string;
  box: [number, number, number, number];
  stationary: boolean;
  score: number;
};

export type FollowState = {
  width: number;
  height: number;
  max_zoom: number;
  objects: FollowObject[];
};

export type DetectionModelInfo = {
  scene: string;
  path: string | null;
  width: number;
  height: number;
  model_type: string;
  labels: string[];
  devices: { device: string; shared: boolean }[];
  cameras: string[];
};

export type DetectionModels = {
  shared_devices: string[];
  models: DetectionModelInfo[];
};

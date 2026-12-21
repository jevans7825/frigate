export type PlateSighting = {
  id: string;
  camera: string;
  label: string;
  plate: string;
  score: number | null;
  name: string | null;
  start_time: number;
  has_snapshot: boolean;
  has_clip: boolean;
  closeup: string | null;
};

export type PlateSummary = {
  plate: string;
  count: number;
  first_seen: number;
  last_seen: number;
  last_event: string;
  name: string | null;
  cameras: string[];
};

export type PlatesResponse = {
  plates: PlateSummary[];
  sightings: PlateSighting[];
  total: number;
};

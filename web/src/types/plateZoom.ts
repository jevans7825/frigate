export type PlateZoomCandidate = {
  text: string;
  confidence: number;
  votes: number;
};

export type PlateZoomCloseup = {
  id: string;
  camera: string;
  event_id: string;
  label: string;
  time: number;
  status: "read" | "no_plate" | "not_read" | "failed";
  plate: string | null;
  confidence: number;
  candidates: PlateZoomCandidate[];
  zoom: number;
  plate_width: number;
  has_image: boolean;
};

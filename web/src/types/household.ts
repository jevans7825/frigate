export type HouseholdMailStatus =
  | { enabled: false }
  | {
      enabled: true;
      camera: string;
      zone: string;
      state: "delivered" | "empty";
      last_delivery: number | null;
      event_id: string | null;
      collected_at: number | null;
    };

export type HouseholdBinStatus =
  | { enabled: false }
  | {
      enabled: true;
      camera: string;
      state: "due" | "done" | "none";
      tonight: string[];
      next_collection: string | null;
      next_bins: string[];
    };

export type HouseholdStatus = {
  camera_offline: { enabled: boolean; offline: { [camera: string]: number } };
  tamper: {
    enabled: boolean;
    cameras: {
      [camera: string]: {
        reasons: string[];
        has_reference: boolean;
        last_check: number | null;
        similarity: number | null;
        sharpness_ratio: number | null;
      };
    };
  };
  mail: HouseholdMailStatus;
  bin_night: HouseholdBinStatus;
};

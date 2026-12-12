export type EventNote = {
  event_id: string;
  notes: string;
  tags: string[];
  updated_by: string | null;
  updated_at: number | null;
};

export type EventTagCount = {
  tag: string;
  count: number;
};

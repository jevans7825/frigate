// fork addition: the math behind the virtual PTZ follow view

export type Rect = { x: number; y: number; width: number; height: number };

export type FollowTransform = { x: number; y: number; scale: number };

type FollowInput = {
  // object box in detect frame pixels: x1, y1, x2, y2
  box: [number, number, number, number];
  detectWidth: number;
  detectHeight: number;
  // where the video sits inside the zoomable content, unscaled
  frame: Rect;
  wrapperWidth: number;
  wrapperHeight: number;
  contentWidth: number;
  contentHeight: number;
  maxZoom: number;
};

// room around the object, so a person keeps some context around them
const WIDTH_MARGIN = 2.2;
const HEIGHT_MARGIN = 1.6;

const clamp = (value: number, low: number, high: number) =>
  Math.min(Math.max(value, low), high);

/**
 * The pan and zoom that centers an object and makes it fill a good part of
 * the view, without showing past the edges of the content.
 */
export function followTransform(input: FollowInput): FollowTransform {
  const [x1, y1, x2, y2] = input.box;
  const scaleX = input.frame.width / input.detectWidth;
  const scaleY = input.frame.height / input.detectHeight;
  const boxWidth = Math.max(1, (x2 - x1) * scaleX);
  const boxHeight = Math.max(1, (y2 - y1) * scaleY);
  const scale = clamp(
    Math.min(
      input.wrapperWidth / (boxWidth * WIDTH_MARGIN),
      input.wrapperHeight / (boxHeight * HEIGHT_MARGIN),
    ),
    1,
    input.maxZoom,
  );
  const centerX = input.frame.x + ((x1 + x2) / 2) * scaleX;
  const centerY = input.frame.y + ((y1 + y2) / 2) * scaleY;

  return {
    scale,
    x: clamp(
      input.wrapperWidth / 2 - centerX * scale,
      Math.min(0, input.wrapperWidth - input.contentWidth * scale),
      0,
    ),
    y: clamp(
      input.wrapperHeight / 2 - centerY * scale,
      Math.min(0, input.wrapperHeight - input.contentHeight * scale),
      0,
    ),
  };
}

export type Candidate = {
  id: string;
  box: [number, number, number, number];
  stationary: boolean;
};

/** Keep following the same object while it is there, else the biggest moving one. */
export function pickTarget<T extends Candidate>(
  objects: T[],
  currentId: string | undefined,
): T | undefined {
  const current = objects.find((obj) => obj.id === currentId);

  if (current) {
    return current;
  }

  const area = (obj: T) =>
    (obj.box[2] - obj.box[0]) * (obj.box[3] - obj.box[1]);
  const sorted = [...objects].sort(
    (a, b) => Number(a.stationary) - Number(b.stationary) || area(b) - area(a),
  );
  return sorted[0];
}

/** Whether a new transform is far enough from the last to be worth moving to. */
export function movedEnough(
  last: FollowTransform | undefined,
  next: FollowTransform,
): boolean {
  if (!last) {
    return true;
  }

  return (
    Math.abs(last.scale - next.scale) / last.scale > 0.05 ||
    Math.abs(last.x - next.x) > 24 ||
    Math.abs(last.y - next.y) > 24
  );
}

export type RecordedTrack = {
  id: string;
  label: string;
  // width and height as fractions of the frame
  size: [number, number];
  // box centers as fractions of the frame, with their times
  path: [number, number, number][];
};

// how far past the ends of a path an object still counts as there
const PATH_SLACK_S = 1.5;

/**
 * Where each followed object is at a moment of recorded footage, as boxes in
 * fractions of the frame, found by interpolating along its path.
 */
export function recordedBoxes(
  tracks: RecordedTrack[],
  time: number,
): Candidate[] {
  const boxes: Candidate[] = [];

  for (const track of tracks) {
    const path = track.path;

    if (
      !path.length ||
      time < path[0][2] - PATH_SLACK_S ||
      time > path[path.length - 1][2] + PATH_SLACK_S
    ) {
      continue;
    }

    let x = path[0][0];
    let y = path[0][1];

    for (let i = 0; i < path.length; i++) {
      const [px, py, pt] = path[i];

      if (pt <= time) {
        x = px;
        y = py;
        continue;
      }

      if (i > 0) {
        const [ax, ay, at] = path[i - 1];
        const along = pt > at ? (time - at) / (pt - at) : 0;
        x = ax + (px - ax) * along;
        y = ay + (py - ay) * along;
      }

      break;
    }

    const [w, h] = track.size;
    boxes.push({
      id: track.id,
      box: [x - w / 2, y - h / 2, x + w / 2, y + h / 2],
      stationary: false,
    });
  }

  return boxes;
}

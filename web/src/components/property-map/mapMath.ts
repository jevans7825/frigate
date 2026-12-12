// fork addition: geometry for the property map and the coverage map

import { CameraPlacement, MapLayout, MapPoint } from "@/types/propertyMap";

/** Unit vector for a map direction, degrees clockwise from the top. */
export function heading(degrees: number): MapPoint {
  const radians = (degrees * Math.PI) / 180;
  return [Math.sin(radians), -Math.cos(radians)];
}

/** Direction from one point to another, degrees clockwise from the top. */
export function bearing(from: MapPoint, to: MapPoint): number {
  const degrees =
    (Math.atan2(to[0] - from[0], from[1] - to[1]) * 180) / Math.PI;
  return (degrees + 360) % 360;
}

export function distance(a: MapPoint, b: MapPoint): number {
  return Math.hypot(a[0] - b[0], a[1] - b[1]);
}

/** How far along a ray it meets a segment, or undefined if it doesn't. */
function rayHit(
  origin: MapPoint,
  dir: MapPoint,
  a: MapPoint,
  b: MapPoint,
): number | undefined {
  const sx = b[0] - a[0];
  const sy = b[1] - a[1];
  const denominator = dir[0] * sy - dir[1] * sx;

  if (Math.abs(denominator) < 1e-9) {
    return undefined;
  }

  const ax = a[0] - origin[0];
  const ay = a[1] - origin[1];
  const along = (ax * sy - ay * sx) / denominator;
  const onSegment = (ax * dir[1] - ay * dir[0]) / denominator;

  return along > 1e-6 && onSegment >= 0 && onSegment <= 1 ? along : undefined;
}

/**
 * What a camera can see: its view cone, cut short wherever a wall is in the
 * way. Returns the outline as map points.
 */
export function viewPolygon(
  placement: CameraPlacement,
  walls: MapPoint[][],
  rays = 72,
): MapPoint[] {
  const origin: MapPoint = [placement.x, placement.y];
  const full = placement.fov >= 360;
  const start = placement.direction - placement.fov / 2;
  const steps = Math.max(2, Math.ceil((rays * placement.fov) / 360));
  const points: MapPoint[] = full ? [] : [origin];

  for (let i = 0; i <= steps; i++) {
    if (full && i === steps) {
      break;
    }

    const dir = heading(start + (placement.fov * i) / steps);
    let reach = placement.range;

    for (const wall of walls) {
      for (let w = 0; w + 1 < wall.length; w++) {
        const hit = rayHit(origin, dir, wall[w], wall[w + 1]);

        if (hit !== undefined && hit < reach) {
          reach = hit;
        }
      }
    }

    points.push([origin[0] + dir[0] * reach, origin[1] + dir[1] * reach]);
  }

  return points;
}

export function pointInPolygon(point: MapPoint, polygon: MapPoint[]): boolean {
  let inside = false;

  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [xi, yi] = polygon[i];
    const [xj, yj] = polygon[j];

    if (
      yi > point[1] !== yj > point[1] &&
      point[0] < ((xj - xi) * (point[1] - yi)) / (yj - yi) + xi
    ) {
      inside = !inside;
    }
  }

  return inside;
}

export type CoverageCell = { x: number; y: number; count: number };

export type Coverage = {
  cell: number;
  cells: CoverageCell[];
  // share of the area seen by no camera, one, and two or more
  blind: number;
  single: number;
  multiple: number;
  // the area looked at, in map units squared, buildings left out
  area: number;
};

/**
 * How many cameras see each part of the property. Cells are counted inside
 * the property outline, or across the whole map when there is none.
 */
export function coverage(
  layout: MapLayout,
  cameras: string[],
  cellsAcross = 70,
): Coverage {
  const cell = Math.max(layout.width, layout.height) / cellsAcross;
  const views = cameras
    .filter((name) => layout.cameras[name])
    .map((name) => viewPolygon(layout.cameras[name], layout.walls));
  const outline = layout.boundary.length >= 3 ? layout.boundary : undefined;
  // a closed wall is a building; inside it isn't counted as a blind spot
  const buildings = layout.walls.filter(
    (wall) =>
      wall.length >= 4 && distance(wall[0], wall[wall.length - 1]) < cell,
  );
  const cells: CoverageCell[] = [];
  let blind = 0;
  let single = 0;
  let multiple = 0;

  for (let y = cell / 2; y < layout.height; y += cell) {
    for (let x = cell / 2; x < layout.width; x += cell) {
      if (
        (outline && !pointInPolygon([x, y], outline)) ||
        buildings.some((building) => pointInPolygon([x, y], building))
      ) {
        continue;
      }

      const count = views.filter((view) => pointInPolygon([x, y], view)).length;
      cells.push({ x, y, count });

      if (count === 0) {
        blind++;
      } else if (count === 1) {
        single++;
      } else {
        multiple++;
      }
    }
  }

  const total = Math.max(cells.length, 1);

  return {
    cell,
    cells,
    blind: blind / total,
    single: single / total,
    multiple: multiple / total,
    area: cells.length * cell * cell,
  };
}

/** A new placement for a camera put down at a point, facing the map center. */
export function newPlacement(layout: MapLayout, at: MapPoint): CameraPlacement {
  const center: MapPoint = [layout.width / 2, layout.height / 2];

  return {
    x: at[0],
    y: at[1],
    direction: distance(at, center) > 1 ? Math.round(bearing(at, center)) : 0,
    fov: 90,
    range: Math.round(Math.max(layout.width, layout.height) / 4),
    calibration: [],
    audio_offset: 0,
  };
}

/** Points along a path as an SVG polyline attribute. */
export function polylinePoints(points: MapPoint[]): string {
  return points.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
}

export const LABEL_COLORS: Record<string, string> = {
  person: "#3b82f6",
  car: "#f59e0b",
  dog: "#10b981",
  cat: "#a855f7",
};

export function labelColor(label: string): string {
  return LABEL_COLORS[label] ?? "#ef4444";
}

// distinct colors for the cameras on a journey
export const SEGMENT_COLORS = [
  "#3b82f6",
  "#f97316",
  "#10b981",
  "#e11d48",
  "#a855f7",
  "#eab308",
];

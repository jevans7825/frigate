import { PointerEvent, ReactNode, useCallback, useMemo, useRef } from "react";
import { useApiHost } from "@/api";
import { cn } from "@/lib/utils";
import { MapLayout, MapPoint } from "@/types/propertyMap";
import { heading, polylinePoints, viewPolygon } from "./mapMath";

export type MapPointerHandler = (
  point: MapPoint,
  event: PointerEvent<SVGSVGElement>,
) => void;

type MapCanvasProps = {
  layout: MapLayout;
  hasImage: boolean;
  // changes when a new image is uploaded, so the browser fetches it again
  imageVersion?: number;
  // cameras whose view cones are drawn
  cones?: string[];
  coneOpacity?: number;
  highlightCamera?: string;
  // cameras drawn dimmed, such as ones turned off on the coverage map
  dimmedCameras?: string[];
  showWalls?: boolean;
  showBoundary?: boolean;
  showLinks?: boolean;
  cameraName: (camera: string) => string;
  onCameraClick?: (camera: string) => void;
  // a pointer moving onto a camera (its name) or off it (null)
  onCameraHover?: (camera: string | null) => void;
  onCameraPointerDown?: (
    camera: string,
    event: PointerEvent<SVGGElement>,
  ) => void;
  onPointerDown?: MapPointerHandler;
  onPointerMove?: MapPointerHandler;
  onPointerUp?: MapPointerHandler;
  onDoubleClick?: () => void;
  // drawn under the cameras, in map units
  underlay?: ReactNode;
  // drawn over the cameras, in map units
  children?: ReactNode;
  // HTML laid over the map, such as a camera preview; position it with
  // percentages of the map's width and height
  overlay?: ReactNode;
  className?: string;
};

/**
 * The property map (fork addition): the map image or a blank grid, with
 * each placed camera, its view cone, walls, and anything passed in, all in
 * map units.
 */
export default function MapCanvas({
  layout,
  hasImage,
  imageVersion,
  cones = [],
  coneOpacity = 0.18,
  highlightCamera,
  dimmedCameras = [],
  showWalls = true,
  showBoundary = true,
  showLinks = false,
  cameraName,
  onCameraClick,
  onCameraHover,
  onCameraPointerDown,
  onPointerDown,
  onPointerMove,
  onPointerUp,
  onDoubleClick,
  underlay,
  children,
  overlay,
  className,
}: MapCanvasProps) {
  const apiHost = useApiHost();
  const svgRef = useRef<SVGSVGElement>(null);
  // one hundredth of the map, for sizes that scale with it
  const unit = Math.max(layout.width, layout.height) / 100;

  const toMap = useCallback((event: PointerEvent<SVGSVGElement>): MapPoint => {
    const svg = svgRef.current;
    const matrix = svg?.getScreenCTM();

    if (!svg || !matrix) {
      return [0, 0];
    }

    const point = svg.createSVGPoint();
    point.x = event.clientX;
    point.y = event.clientY;
    const mapped = point.matrixTransform(matrix.inverse());
    return [mapped.x, mapped.y];
  }, []);

  const views = useMemo(
    () =>
      cones
        .filter((name) => layout.cameras[name])
        .map((name) => ({
          name,
          points: viewPolygon(layout.cameras[name], layout.walls),
        })),
    [cones, layout],
  );

  return (
    <div
      className={cn(
        "relative mx-auto w-full overflow-hidden rounded-lg border",
        className,
      )}
      style={{
        aspectRatio: `${layout.width} / ${layout.height}`,
        // keep the whole map on screen on wide windows
        maxWidth: `calc(75vh * ${layout.width / layout.height})`,
      }}
    >
      <svg
        ref={svgRef}
        data-testid="property-map"
        className="absolute inset-0 size-full touch-none select-none"
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        preserveAspectRatio="xMidYMid meet"
        onPointerDown={
          onPointerDown ? (e) => onPointerDown(toMap(e), e) : undefined
        }
        onPointerMove={
          onPointerMove ? (e) => onPointerMove(toMap(e), e) : undefined
        }
        onPointerUp={onPointerUp ? (e) => onPointerUp(toMap(e), e) : undefined}
        onDoubleClick={onDoubleClick}
      >
        <defs>
          <pattern
            id="map-grid"
            width={unit * 5}
            height={unit * 5}
            patternUnits="userSpaceOnUse"
          >
            <path
              d={`M ${unit * 5} 0 L 0 0 0 ${unit * 5}`}
              fill="none"
              className="stroke-muted-foreground/20"
              strokeWidth={unit * 0.08}
            />
          </pattern>
        </defs>
        <rect
          width={layout.width}
          height={layout.height}
          className="fill-secondary"
        />
        {hasImage ? (
          <image
            href={`${apiHost}api/property-map/image?v=${imageVersion ?? 0}`}
            width={layout.width}
            height={layout.height}
            preserveAspectRatio="none"
          />
        ) : (
          <rect
            width={layout.width}
            height={layout.height}
            fill="url(#map-grid)"
          />
        )}
        {showBoundary && layout.boundary.length >= 3 && (
          <polygon
            points={polylinePoints(layout.boundary)}
            fill="none"
            stroke="#22c55e"
            strokeWidth={unit * 0.35}
            strokeDasharray={`${unit} ${unit * 0.6}`}
          />
        )}
        {views.map(({ name, points }) => (
          <polygon
            key={`cone-${name}`}
            points={polylinePoints(points)}
            fill={name === highlightCamera ? "#f59e0b" : "#3b82f6"}
            fillOpacity={
              dimmedCameras.includes(name) ? coneOpacity / 4 : coneOpacity
            }
            stroke={name === highlightCamera ? "#f59e0b" : "#3b82f6"}
            strokeOpacity={0.6}
            strokeWidth={unit * 0.15}
          />
        ))}
        {underlay}
        {showWalls &&
          layout.walls.map((wall, index) => (
            <polyline
              key={`wall-${index}`}
              points={polylinePoints(wall)}
              fill="none"
              stroke="#78350f"
              strokeWidth={unit * 0.6}
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          ))}
        {showLinks &&
          layout.links.map(([a, b]) => {
            const from = layout.cameras[a];
            const to = layout.cameras[b];

            return from && to ? (
              <line
                key={`link-${a}-${b}`}
                x1={from.x}
                y1={from.y}
                x2={to.x}
                y2={to.y}
                stroke="#a855f7"
                strokeWidth={unit * 0.3}
                strokeDasharray={`${unit * 0.8} ${unit * 0.5}`}
              />
            ) : null;
          })}
        {Object.entries(layout.cameras).map(([name, placement]) => {
          const [dx, dy] = heading(placement.direction);
          const dimmed = dimmedCameras.includes(name);

          return (
            <g
              key={`camera-${name}`}
              data-testid={`map-camera-${name}`}
              className={cn(
                (onCameraClick || onCameraPointerDown) && "cursor-pointer",
              )}
              opacity={dimmed ? 0.4 : 1}
              onClick={onCameraClick ? () => onCameraClick(name) : undefined}
              onPointerEnter={
                onCameraHover
                  ? (e) => e.pointerType === "mouse" && onCameraHover(name)
                  : undefined
              }
              onPointerLeave={
                onCameraHover
                  ? (e) => e.pointerType === "mouse" && onCameraHover(null)
                  : undefined
              }
              onPointerDown={
                onCameraPointerDown
                  ? (e) => onCameraPointerDown(name, e)
                  : undefined
              }
            >
              <line
                x1={placement.x}
                y1={placement.y}
                x2={placement.x + dx * unit * 3}
                y2={placement.y + dy * unit * 3}
                stroke={name === highlightCamera ? "#f59e0b" : "#1d4ed8"}
                strokeWidth={unit * 0.6}
                strokeLinecap="round"
              />
              <circle
                cx={placement.x}
                cy={placement.y}
                r={unit * 1.5}
                fill={name === highlightCamera ? "#f59e0b" : "#1d4ed8"}
                stroke="white"
                strokeWidth={unit * 0.3}
              />
              <text
                x={placement.x}
                y={placement.y - unit * 2.4}
                textAnchor="middle"
                fontSize={unit * 2}
                fontWeight={600}
                className="fill-white"
                stroke="black"
                strokeOpacity={0.7}
                strokeWidth={unit * 0.35}
                paintOrder="stroke"
              >
                {cameraName(name)}
              </text>
            </g>
          );
        })}
        {children}
      </svg>
      {overlay}
    </div>
  );
}

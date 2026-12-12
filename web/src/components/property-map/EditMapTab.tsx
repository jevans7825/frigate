import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import axios from "axios";
import { toast } from "sonner";
import { LuImagePlus, LuTrash2, LuUndo2 } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { cn } from "@/lib/utils";
import {
  CameraPlacement,
  MapLayout,
  MapPoint,
  PropertyMapResponse,
} from "@/types/propertyMap";
import { useCameraFriendlyName } from "@/components/insights/names";
import MapCanvas from "./MapCanvas";
import CalibrateDialog from "./CalibrateDialog";
import {
  bearing,
  distance,
  heading,
  newPlacement,
  polylinePoints,
} from "./mapMath";

type Tool = "select" | "place" | "wall" | "boundary" | "scale";

type EditMapTabProps = {
  map: PropertyMapResponse;
  imageVersion: number;
  onSaved: (imageChanged: boolean) => void;
};

type Drag = { camera: string; part: "body" | "aim" };

const copyLayout = (layout: MapLayout): MapLayout =>
  JSON.parse(JSON.stringify(layout));

/**
 * Map editor (admin): upload a plan of the property, put each camera where
 * it is and point it the way it looks, draw walls that block the view and
 * the property outline, and set the map's scale.
 */
export default function EditMapTab({
  map,
  imageVersion,
  onSaved,
}: EditMapTabProps) {
  const { t } = useTranslation(["views/propertyMap"]);
  const cameraName = useCameraFriendlyName();
  const [layout, setLayout] = useState<MapLayout>(() => copyLayout(map.layout));
  const [dirty, setDirty] = useState(false);
  const [tool, setTool] = useState<Tool>("select");
  const [selected, setSelected] = useState<string>();
  const [placing, setPlacing] = useState<string>();
  const [drawing, setDrawing] = useState<MapPoint[]>([]);
  const [scaleMeters, setScaleMeters] = useState("");
  const [calibrating, setCalibrating] = useState<string>();
  const [saving, setSaving] = useState(false);
  const drag = useRef<Drag | undefined>(undefined);
  const fileInput = useRef<HTMLInputElement>(null);
  const unit = Math.max(layout.width, layout.height) / 100;
  const cameras = Object.keys(map.cameras);
  const placed = cameras.filter((name) => layout.cameras[name]);

  // a fresh copy whenever the saved map changes, unless edits are pending
  useEffect(() => {
    if (!dirty) {
      setLayout(copyLayout(map.layout));
    }
    // only when the saved layout changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map.layout]);

  const change = (update: (draft: MapLayout) => void) => {
    setLayout((current) => {
      const draft = copyLayout(current);
      update(draft);
      return draft;
    });
    setDirty(true);
  };

  const changeCamera = (camera: string, values: Partial<CameraPlacement>) =>
    change((draft) => {
      draft.cameras[camera] = { ...draft.cameras[camera], ...values };
    });

  const pickTool = (next: Tool) => {
    setTool(next);
    setDrawing([]);
    setPlacing(undefined);
  };

  const finishDrawing = () => {
    if (tool === "wall" && drawing.length >= 2) {
      change((draft) => {
        draft.walls.push(drawing);
      });
    }

    if (tool === "boundary" && drawing.length >= 3) {
      change((draft) => {
        draft.boundary = drawing;
      });
    }

    setDrawing([]);
  };

  const onMapDown = (point: MapPoint) => {
    if (tool === "place" && placing) {
      change((draft) => {
        draft.cameras[placing] = newPlacement(draft, point);
      });
      setSelected(placing);
      pickTool("select");
      return;
    }

    if (
      tool === "wall" &&
      drawing.length >= 3 &&
      distance(point, drawing[0]) < unit * 1.5
    ) {
      // ending on the first point closes the wall around a building
      const closed = [...drawing, drawing[0]];
      change((draft) => {
        draft.walls.push(closed);
      });
      setDrawing([]);
      return;
    }

    if (tool === "wall" || tool === "boundary") {
      setDrawing((points) => [...points, point]);
      return;
    }

    if (tool === "scale") {
      setDrawing((points) =>
        points.length >= 2 ? [point] : [...points, point],
      );
    }
  };

  const onMapMove = (point: MapPoint) => {
    const current = drag.current;

    if (!current) {
      return;
    }

    if (current.part === "body") {
      changeCamera(current.camera, {
        x: Math.round(point[0]),
        y: Math.round(point[1]),
      });
    } else {
      const placement = layout.cameras[current.camera];
      changeCamera(current.camera, {
        direction: Math.round(bearing([placement.x, placement.y], point)),
      });
    }
  };

  const applyScale = () => {
    const meters = Number(scaleMeters);

    if (drawing.length !== 2 || !(meters > 0)) {
      return;
    }

    const units = distance(drawing[0], drawing[1]);

    if (units > 0) {
      change((draft) => {
        draft.meters_per_unit = meters / units;
      });
    }

    setDrawing([]);
    setScaleMeters("");
    pickTool("select");
  };

  const toggleLink = (a: string, b: string) =>
    change((draft) => {
      const has = draft.links.some(
        ([x, y]) => (x === a && y === b) || (x === b && y === a),
      );
      draft.links = has
        ? draft.links.filter(
            ([x, y]) => !((x === a && y === b) || (x === b && y === a)),
          )
        : [...draft.links, [a, b]];
    });

  const save = async () => {
    setSaving(true);

    try {
      await axios.put("property-map", layout);
      setDirty(false);
      toast.success(t("edit.saved"), { position: "top-center" });
      onSaved(false);
    } catch {
      toast.error(t("edit.saveFailed"), { position: "top-center" });
    } finally {
      setSaving(false);
    }
  };

  const upload = async (file: File) => {
    // keep edits made so far, then stretch them onto the new image
    const form = new FormData();
    form.append("file", file);

    try {
      if (dirty) {
        await axios.put("property-map", layout);
      }

      const response = await axios.post("property-map/image", form);
      setLayout(copyLayout(response.data.layout));
      setDirty(false);
      onSaved(true);
    } catch {
      toast.error(t("edit.uploadFailed"), { position: "top-center" });
    }
  };

  const removeImage = async () => {
    try {
      await axios.delete("property-map/image");
      onSaved(true);
    } catch {
      toast.error(t("edit.saveFailed"), { position: "top-center" });
    }
  };

  const pairs = useMemo(() => {
    const result: [string, string][] = [];
    placed.forEach((a, i) =>
      placed.slice(i + 1).forEach((b) => result.push([a, b])),
    );
    return result;
  }, [placed]);

  const selectedPlacement = selected ? layout.cameras[selected] : undefined;
  const hint =
    tool === "place" && placing
      ? t("edit.hints.place", { camera: cameraName(placing) })
      : t(`edit.hints.${tool}`);

  return (
    <div className="flex flex-col gap-3 lg:flex-row">
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex flex-wrap items-center gap-1">
          {(["select", "wall", "boundary", "scale"] as Tool[]).map((name) => (
            <Button
              key={name}
              size="sm"
              variant={tool === name ? "select" : "default"}
              onClick={() => pickTool(name)}
            >
              {t(`edit.tools.${name}`)}
            </Button>
          ))}
          {(tool === "wall" || tool === "boundary") && (
            <>
              <Button
                size="sm"
                disabled={drawing.length < (tool === "wall" ? 2 : 3)}
                onClick={finishDrawing}
              >
                {t("edit.finish")}
              </Button>
              <Button
                size="sm"
                aria-label={t("edit.undoPoint")}
                disabled={drawing.length === 0}
                onClick={() => setDrawing((points) => points.slice(0, -1))}
              >
                <LuUndo2 className="size-4" />
              </Button>
            </>
          )}
          {tool === "wall" && layout.walls.length > 0 && (
            <Button
              size="sm"
              onClick={() =>
                change((draft) => {
                  draft.walls = [];
                })
              }
            >
              {t("edit.clearWalls")}
            </Button>
          )}
          {tool === "boundary" && layout.boundary.length > 0 && (
            <Button
              size="sm"
              onClick={() =>
                change((draft) => {
                  draft.boundary = [];
                })
              }
            >
              {t("edit.clearBoundary")}
            </Button>
          )}
        </div>
        <div className="text-xs text-muted-foreground">{hint}</div>
        {tool === "scale" && drawing.length === 2 && (
          <div className="flex items-center gap-2">
            <Label htmlFor="map-scale">{t("edit.scaleMeters")}</Label>
            <Input
              id="map-scale"
              type="number"
              min={0}
              step={0.1}
              className="w-28"
              value={scaleMeters}
              onChange={(e) => setScaleMeters(e.target.value)}
            />
            <Button size="sm" variant="select" onClick={applyScale}>
              {t("edit.setScale")}
            </Button>
          </div>
        )}
        <MapCanvas
          className={cn(tool !== "select" && "cursor-crosshair")}
          layout={layout}
          hasImage={map.has_image}
          imageVersion={imageVersion}
          cones={placed}
          highlightCamera={selected}
          showLinks
          cameraName={cameraName}
          onCameraPointerDown={(camera, e) => {
            if (tool !== "select") {
              return;
            }

            e.stopPropagation();
            (
              e.currentTarget.ownerSVGElement ?? e.currentTarget
            ).setPointerCapture?.(e.pointerId);
            setSelected(camera);
            drag.current = { camera, part: "body" };
          }}
          onPointerDown={onMapDown}
          onPointerMove={onMapMove}
          onPointerUp={() => {
            drag.current = undefined;
          }}
          onDoubleClick={finishDrawing}
        >
          {selectedPlacement && selected && tool === "select" && (
            // drag to aim the camera
            <circle
              data-testid="map-aim-handle"
              cx={
                selectedPlacement.x +
                heading(selectedPlacement.direction)[0] * unit * 6
              }
              cy={
                selectedPlacement.y +
                heading(selectedPlacement.direction)[1] * unit * 6
              }
              r={unit * 1.1}
              fill="#f59e0b"
              stroke="white"
              strokeWidth={unit * 0.25}
              className="cursor-grab"
              onPointerDown={(e) => {
                e.stopPropagation();
                (
                  e.currentTarget.ownerSVGElement ?? e.currentTarget
                ).setPointerCapture?.(e.pointerId);
                drag.current = { camera: selected, part: "aim" };
              }}
            />
          )}
          {drawing.length > 0 && (
            <>
              <polyline
                points={polylinePoints(
                  tool === "boundary" && drawing.length >= 3
                    ? [...drawing, drawing[0]]
                    : drawing,
                )}
                fill="none"
                stroke={
                  tool === "scale"
                    ? "#f59e0b"
                    : tool === "wall"
                      ? "#78350f"
                      : "#22c55e"
                }
                strokeWidth={unit * 0.5}
                strokeDasharray={`${unit} ${unit * 0.5}`}
              />
              {drawing.map(([x, y], index) => (
                <circle
                  key={index}
                  cx={x}
                  cy={y}
                  r={unit * 0.7}
                  fill="white"
                  stroke="black"
                  strokeWidth={unit * 0.15}
                />
              ))}
            </>
          )}
        </MapCanvas>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="select" disabled={!dirty || saving} onClick={save}>
            {t("edit.save")}
          </Button>
          <Button
            disabled={!dirty}
            onClick={() => {
              setLayout(copyLayout(map.layout));
              setDirty(false);
            }}
          >
            {t("edit.discard")}
          </Button>
          {dirty && (
            <span className="text-xs text-muted-foreground">
              {t("edit.unsaved")}
            </span>
          )}
        </div>
      </div>
      <div className="flex w-full flex-col gap-4 lg:w-80">
        <div className="flex flex-col gap-2 rounded-lg border bg-card p-3">
          <div className="font-medium">{t("edit.image")}</div>
          <div className="text-xs text-muted-foreground">
            {t("edit.imageHint")}
          </div>
          <input
            ref={fileInput}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            className="hidden"
            data-testid="map-image-input"
            onChange={(e) => {
              const file = e.target.files?.[0];

              if (file) {
                upload(file);
              }

              e.target.value = "";
            }}
          />
          <div className="flex gap-2">
            <Button
              size="sm"
              className="flex items-center gap-1"
              onClick={() => fileInput.current?.click()}
            >
              <LuImagePlus className="size-4" />
              {map.has_image ? t("edit.replaceImage") : t("edit.uploadImage")}
            </Button>
            {map.has_image && (
              <Button size="sm" onClick={removeImage}>
                {t("edit.removeImage")}
              </Button>
            )}
          </div>
          <div className="text-xs text-muted-foreground">
            {layout.meters_per_unit
              ? t("edit.scaleSet", {
                  value: (layout.meters_per_unit * 100).toFixed(1),
                })
              : t("edit.noScale")}
          </div>
        </div>
        <div className="flex flex-col gap-2 rounded-lg border bg-card p-3">
          <div className="font-medium">{t("edit.cameras")}</div>
          {cameras.map((name) => (
            <div key={name} className="flex items-center justify-between gap-2">
              <button
                className={cn(
                  "truncate text-left text-sm",
                  name === selected && "font-semibold text-selected",
                )}
                disabled={!layout.cameras[name]}
                onClick={() => setSelected(name)}
              >
                {cameraName(name)}
              </button>
              {layout.cameras[name] ? (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t("edit.removeCamera", {
                    camera: cameraName(name),
                  })}
                  onClick={() => {
                    change((draft) => {
                      delete draft.cameras[name];
                      draft.links = draft.links.filter(
                        ([a, b]) => a !== name && b !== name,
                      );
                    });
                    setSelected(undefined);
                  }}
                >
                  <LuTrash2 className="size-4" />
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant={placing === name ? "select" : "default"}
                  onClick={() => {
                    setTool("place");
                    setPlacing(name);
                    setDrawing([]);
                  }}
                >
                  {t("edit.place")}
                </Button>
              )}
            </div>
          ))}
        </div>
        {selected && selectedPlacement && (
          <div
            className="flex flex-col gap-3 rounded-lg border bg-card p-3"
            data-testid="map-camera-settings"
          >
            <div className="font-medium">{cameraName(selected)}</div>
            {(
              [
                ["direction", 0, 359, 1],
                ["fov", 10, 360, 1],
                ["range", 10, Math.max(layout.width, layout.height), 1],
              ] as [keyof CameraPlacement, number, number, number][]
            ).map(([key, min, max, step]) => (
              <div key={key} className="flex flex-col gap-1">
                <div className="flex justify-between text-xs">
                  <span>{t(`edit.fields.${key}`)}</span>
                  <span className="text-muted-foreground">
                    {key === "range" && layout.meters_per_unit
                      ? t("edit.meters", {
                          value: Math.round(
                            selectedPlacement.range * layout.meters_per_unit,
                          ),
                        })
                      : Math.round(selectedPlacement[key] as number)}
                  </span>
                </div>
                <Slider
                  min={min}
                  max={max}
                  step={step}
                  value={[selectedPlacement[key] as number]}
                  onValueChange={([value]) =>
                    changeCamera(selected, { [key]: value })
                  }
                />
              </div>
            ))}
            {map.cameras[selected]?.audio && (
              <div className="flex flex-col gap-1">
                <div className="flex justify-between text-xs">
                  <span>{t("edit.fields.audio_offset")}</span>
                  <span className="text-muted-foreground">
                    {t("edit.decibels", {
                      value: selectedPlacement.audio_offset,
                    })}
                  </span>
                </div>
                <Slider
                  min={-20}
                  max={20}
                  step={1}
                  value={[selectedPlacement.audio_offset]}
                  onValueChange={([value]) =>
                    changeCamera(selected, { audio_offset: value })
                  }
                />
              </div>
            )}
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs text-muted-foreground">
                {selectedPlacement.calibration.length >= 4
                  ? t("edit.calibrated", {
                      count: selectedPlacement.calibration.length,
                    })
                  : t("edit.notCalibrated")}
              </span>
              <Button size="sm" onClick={() => setCalibrating(selected)}>
                {t("edit.calibrate")}
              </Button>
            </div>
          </div>
        )}
        {pairs.length > 0 && (
          <div className="flex flex-col gap-2 rounded-lg border bg-card p-3">
            <div className="font-medium">{t("edit.walkways")}</div>
            <div className="text-xs text-muted-foreground">
              {t("edit.walkwaysHint")}
            </div>
            {pairs.map(([a, b]) => {
              const id = `link-${a}-${b}`;
              return (
                <div key={id} className="flex items-center gap-2">
                  <Checkbox
                    id={id}
                    checked={layout.links.some(
                      ([x, y]) => (x === a && y === b) || (x === b && y === a),
                    )}
                    onCheckedChange={() => toggleLink(a, b)}
                  />
                  <Label htmlFor={id} className="text-sm font-normal">
                    {t("edit.walkway", {
                      a: cameraName(a),
                      b: cameraName(b),
                    })}
                  </Label>
                </div>
              );
            })}
          </div>
        )}
      </div>
      {calibrating && layout.cameras[calibrating] && (
        <CalibrateDialog
          camera={calibrating}
          layout={layout}
          hasImage={map.has_image}
          imageVersion={imageVersion}
          onCancel={() => setCalibrating(undefined)}
          onSave={(calibration) => {
            changeCamera(calibrating, { calibration });
            setCalibrating(undefined);
          }}
        />
      )}
    </div>
  );
}

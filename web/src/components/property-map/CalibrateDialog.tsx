import { MouseEvent, useState } from "react";
import { useTranslation } from "react-i18next";
import { useApiHost } from "@/api";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { CalibrationPair, MapLayout, MapPoint } from "@/types/propertyMap";
import { useCameraFriendlyName } from "@/components/insights/names";
import MapCanvas from "./MapCanvas";

type CalibrateDialogProps = {
  camera: string;
  layout: MapLayout;
  hasImage: boolean;
  imageVersion: number;
  onCancel: () => void;
  onSave: (calibration: CalibrationPair[]) => void;
};

/**
 * Calibration: pick spots on the ground in the camera's picture and the same
 * spots on the map, such as the corners of a driveway. With four or more, an
 * object's place on the map is worked out exactly instead of guessed.
 */
export default function CalibrateDialog({
  camera,
  layout,
  hasImage,
  imageVersion,
  onCancel,
  onSave,
}: CalibrateDialogProps) {
  const { t } = useTranslation(["views/propertyMap"]);
  const apiHost = useApiHost();
  const cameraName = useCameraFriendlyName();
  const [pairs, setPairs] = useState<CalibrationPair[]>(
    layout.cameras[camera].calibration,
  );
  const [pending, setPending] = useState<MapPoint>();
  const unit = Math.max(layout.width, layout.height) / 100;

  const pickFrame = (e: MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    setPending([
      Number(((e.clientX - rect.left) / rect.width).toFixed(4)),
      Number(((e.clientY - rect.top) / rect.height).toFixed(4)),
    ]);
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onCancel()}>
      <DialogContent className="max-w-6xl">
        <DialogHeader>
          <DialogTitle>
            {t("calibrate.title", { camera: cameraName(camera) })}
          </DialogTitle>
          <DialogDescription>{t("calibrate.description")}</DialogDescription>
        </DialogHeader>
        <div className="text-sm font-medium">
          {pending
            ? t("calibrate.stepMap", { number: pairs.length + 1 })
            : t("calibrate.stepFrame", { number: pairs.length + 1 })}
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div
            className="relative cursor-crosshair overflow-hidden rounded-lg border"
            data-testid="calibrate-frame"
            onClick={pickFrame}
          >
            <img
              className="w-full"
              src={`${apiHost}api/${camera}/latest.webp?height=480`}
              alt={cameraName(camera)}
              draggable={false}
            />
            {[
              ...pairs.map((pair) => pair.frame),
              ...(pending ? [pending] : []),
            ].map(([x, y], index) => (
              <span
                key={index}
                className="absolute flex size-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 border-white bg-orange-500 text-xs font-bold text-white"
                style={{ left: `${x * 100}%`, top: `${y * 100}%` }}
              >
                {index + 1}
              </span>
            ))}
          </div>
          <MapCanvas
            className={pending ? "cursor-crosshair" : undefined}
            layout={layout}
            hasImage={hasImage}
            imageVersion={imageVersion}
            cones={[camera]}
            highlightCamera={camera}
            cameraName={cameraName}
            onPointerDown={(point) => {
              if (!pending) {
                return;
              }

              setPairs((current) => [
                ...current,
                {
                  frame: pending,
                  map: [Math.round(point[0]), Math.round(point[1])],
                },
              ]);
              setPending(undefined);
            }}
          >
            {pairs.map((pair, index) => (
              <g key={index}>
                <circle
                  cx={pair.map[0]}
                  cy={pair.map[1]}
                  r={unit * 1.4}
                  fill="#f97316"
                  stroke="white"
                  strokeWidth={unit * 0.3}
                />
                <text
                  x={pair.map[0]}
                  y={pair.map[1] + unit * 0.6}
                  textAnchor="middle"
                  fontSize={unit * 1.6}
                  fontWeight={700}
                  className="fill-white"
                >
                  {index + 1}
                </text>
              </g>
            ))}
          </MapCanvas>
        </div>
        <div className="text-xs text-muted-foreground">
          {t("calibrate.count", { count: pairs.length })}
        </div>
        <DialogFooter className="gap-2">
          <Button
            disabled={pairs.length === 0 && !pending}
            onClick={() => {
              setPairs([]);
              setPending(undefined);
            }}
          >
            {t("calibrate.clear")}
          </Button>
          <Button onClick={onCancel}>{t("calibrate.cancel")}</Button>
          <Button
            variant="select"
            disabled={pairs.length > 0 && pairs.length < 4}
            onClick={() => onSave(pairs)}
          >
            {t("calibrate.save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

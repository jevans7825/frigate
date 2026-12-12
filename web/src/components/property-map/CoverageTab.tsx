import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { PropertyMapResponse } from "@/types/propertyMap";
import { useCameraFriendlyName } from "@/components/insights/names";
import MapCanvas from "./MapCanvas";
import { coverage } from "./mapMath";

type CoverageTabProps = {
  map: PropertyMapResponse;
  imageVersion: number;
};

const percent = (share: number) => `${Math.round(share * 100)}%`;

/**
 * Coverage map: what each camera sees, cut off by walls, and the blind spots
 * no camera sees. Cameras can be switched off to see what would be missed.
 */
export default function CoverageTab({ map, imageVersion }: CoverageTabProps) {
  const { t } = useTranslation(["views/propertyMap"]);
  const cameraName = useCameraFriendlyName();
  const layout = map.layout;
  const placed = useMemo(() => Object.keys(layout.cameras), [layout]);
  const [off, setOff] = useState<string[]>([]);
  const on = useMemo(
    () => placed.filter((name) => !off.includes(name)),
    [off, placed],
  );
  const result = useMemo(() => coverage(layout, on), [layout, on]);
  const meters = layout.meters_per_unit;

  const stats = [
    { key: "covered", value: percent(1 - result.blind), tone: "text-success" },
    { key: "multiple", value: percent(result.multiple), tone: "" },
    { key: "blind", value: percent(result.blind), tone: "text-danger" },
  ];

  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        {stats.map((stat) => (
          <div
            key={stat.key}
            data-testid={`coverage-${stat.key}`}
            className="flex flex-col rounded-lg border bg-card p-3"
          >
            <div className="text-xs text-muted-foreground">
              {t(`coverage.${stat.key}`)}
            </div>
            <div className={`text-2xl font-semibold ${stat.tone}`}>
              {stat.value}
            </div>
          </div>
        ))}
        {meters && (
          <div className="flex flex-col rounded-lg border bg-card p-3">
            <div className="text-xs text-muted-foreground">
              {t("coverage.blindArea")}
            </div>
            <div className="text-2xl font-semibold">
              {t("coverage.squareMeters", {
                value: Math.round(result.area * result.blind * meters * meters),
              })}
            </div>
          </div>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-1">
        <span className="mr-1 text-sm text-muted-foreground">
          {t("coverage.cameras")}
        </span>
        {placed.map((name) => (
          <Button
            key={name}
            size="sm"
            variant={off.includes(name) ? "default" : "select"}
            aria-pressed={!off.includes(name)}
            onClick={() =>
              setOff((current) =>
                current.includes(name)
                  ? current.filter((c) => c !== name)
                  : [...current, name],
              )
            }
          >
            {cameraName(name)}
          </Button>
        ))}
      </div>
      <MapCanvas
        layout={layout}
        hasImage={map.has_image}
        imageVersion={imageVersion}
        cones={on}
        coneOpacity={0.08}
        dimmedCameras={off}
        cameraName={cameraName}
        underlay={result.cells.map((cell) => (
          <rect
            key={`${cell.x}-${cell.y}`}
            x={cell.x - result.cell / 2}
            y={cell.y - result.cell / 2}
            width={result.cell}
            height={result.cell}
            fill={cell.count === 0 ? "#ef4444" : "#22c55e"}
            fillOpacity={
              cell.count === 0 ? 0.35 : cell.count === 1 ? 0.15 : 0.35
            }
          />
        ))}
      />
      <div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
        <span className="flex items-center gap-1">
          <span className="size-3 rounded-sm bg-red-500/60" />
          {t("coverage.legend.blind")}
        </span>
        <span className="flex items-center gap-1">
          <span className="size-3 rounded-sm bg-green-500/30" />
          {t("coverage.legend.single")}
        </span>
        <span className="flex items-center gap-1">
          <span className="size-3 rounded-sm bg-green-500/60" />
          {t("coverage.legend.multiple")}
        </span>
      </div>
      <div className="text-xs text-muted-foreground">
        {layout.boundary.length >= 3
          ? t("coverage.hint")
          : t("coverage.hintNoBoundary")}
      </div>
    </div>
  );
}

import { Fragment, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { LuArrowRight, LuPlay, LuUnlink } from "react-icons/lu";
import { useApiHost } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { cn } from "@/lib/utils";
import { Journey, PropertyMapResponse } from "@/types/propertyMap";
import { getTranslatedLabel } from "@/utils/i18n";
import {
  useCameraFriendlyName,
  useOpenInHistory,
} from "@/components/insights/names";
import { useToolTime } from "@/components/video-tools/useToolTime";
import MapCanvas from "./MapCanvas";
import { SEGMENT_COLORS, polylinePoints } from "./mapMath";
import { journeyPlayerUrl, periodAfter } from "./usePropertyMap";

type JourneysTabProps = {
  map: PropertyMapResponse;
  imageVersion: number;
};

/** People and other objects followed from camera to camera. */
export default function JourneysTab({ map, imageVersion }: JourneysTabProps) {
  const { t } = useTranslation(["views/propertyMap"]);
  const navigate = useNavigate();
  const apiHost = useApiHost();
  const isAdmin = useIsAdmin();
  const formatTime = useToolTime();
  const cameraName = useCameraFriendlyName();
  const openInHistory = useOpenInHistory();
  const [period, setPeriod] = useState("day");
  // fixed for the period, so the request isn't remade every render
  const after = useMemo(() => Math.floor(periodAfter(period)), [period]);
  const { data, mutate } = useSWR<{ journeys: Journey[] }>(
    `property-map/journeys?after=${after}`,
    { refreshInterval: 15000 },
  );
  const [selectedId, setSelectedId] = useState<string>();
  const journeys = useMemo(() => data?.journeys ?? [], [data]);
  const selected =
    journeys.find((journey) => journey.identity === selectedId) ?? journeys[0];
  const layout = map.layout;
  const unit = Math.max(layout.width, layout.height) / 100;

  const cameraColor = useMemo(() => {
    const colors: Record<string, string> = {};
    (selected?.cameras ?? []).forEach((camera) => {
      colors[camera] ??=
        SEGMENT_COLORS[Object.keys(colors).length % SEGMENT_COLORS.length];
    });
    return colors;
  }, [selected]);

  const unlink = async (linkId: string) => {
    try {
      await axios.delete(`property-map/links/${linkId}`);
      toast.success(t("journeys.unlinked"), { position: "top-center" });
      mutate();
    } catch {
      toast.error(t("journeys.unlinkFailed"), { position: "top-center" });
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm text-muted-foreground">
          {map.cross_camera.enabled
            ? t("journeys.summary", { count: journeys.length })
            : t("journeys.disabled")}
        </div>
        <Select value={period} onValueChange={setPeriod}>
          <SelectTrigger className="w-40">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="day">{t("period.day")}</SelectItem>
            <SelectItem value="week">{t("period.week")}</SelectItem>
          </SelectContent>
        </Select>
      </div>
      {journeys.length === 0 ? (
        <div className="p-8 text-center text-muted-foreground">
          {t("journeys.none")}
        </div>
      ) : (
        <div className="flex flex-col gap-3 lg:flex-row">
          <div className="flex w-full flex-col gap-2 lg:w-[26rem]">
            {journeys.map((journey) => (
              <div
                key={journey.identity}
                data-testid={`journey-${journey.identity}`}
                className={cn(
                  "flex flex-col gap-2 rounded-lg border p-3 text-left",
                  journey === selected
                    ? "border-selected bg-secondary"
                    : "bg-card",
                )}
              >
                <button
                  type="button"
                  className="flex flex-col gap-2 text-left"
                  aria-pressed={journey === selected}
                  onClick={() => setSelectedId(journey.identity)}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <div className="font-medium">
                      {journey.names.length
                        ? journey.names.join(", ")
                        : getTranslatedLabel(journey.label)}
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {formatTime(journey.start_time)}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-1 text-sm">
                    {journey.segments.map((segment, index) => (
                      <Fragment key={segment.event_id}>
                        {index > 0 && (
                          <span className="flex items-center gap-0.5 text-xs text-muted-foreground">
                            <LuArrowRight className="size-3" />
                            {segment.gap !== null &&
                              t("journeys.gap", {
                                seconds: Math.round(segment.gap),
                              })}
                          </span>
                        )}
                        <Badge variant="outline">
                          {cameraName(segment.camera)}
                        </Badge>
                      </Fragment>
                    ))}
                  </div>
                </button>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  {journey.score !== null && (
                    <span className="text-xs text-muted-foreground">
                      {t("journeys.confidence", {
                        value: Math.round(journey.score * 100),
                      })}
                    </span>
                  )}
                  <Button
                    size="sm"
                    variant="select"
                    className="flex items-center gap-1"
                    onClick={() => navigate(journeyPlayerUrl(journey))}
                  >
                    <LuPlay className="size-4" />
                    {t("journeys.play")}
                  </Button>
                </div>
              </div>
            ))}
          </div>
          {selected && (
            <div className="flex min-w-0 flex-1 flex-col gap-3">
              <MapCanvas
                layout={layout}
                hasImage={map.has_image}
                imageVersion={imageVersion}
                cones={[...new Set(selected.cameras)]}
                coneOpacity={0.08}
                cameraName={cameraName}
              >
                {selected.segments.map((segment, index) => {
                  const color = cameraColor[segment.camera];
                  const points = segment.path.map(
                    ([x, y]) => [x, y] as [number, number],
                  );
                  const next = selected.segments[index + 1]?.path[0];
                  const last = points[points.length - 1];

                  return (
                    <g key={`path-${segment.event_id}`}>
                      {points.length > 1 && (
                        <polyline
                          points={polylinePoints(points)}
                          fill="none"
                          stroke={color}
                          strokeWidth={unit * 0.6}
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        />
                      )}
                      {last && next && (
                        // out of view between the two cameras
                        <line
                          x1={last[0]}
                          y1={last[1]}
                          x2={next[0]}
                          y2={next[1]}
                          stroke={color}
                          strokeWidth={unit * 0.4}
                          strokeDasharray={`${unit} ${unit * 0.7}`}
                        />
                      )}
                      {points[0] && (
                        <circle
                          cx={points[0][0]}
                          cy={points[0][1]}
                          r={unit * (index === 0 ? 1.4 : 0.9)}
                          fill={color}
                          stroke="white"
                          strokeWidth={unit * 0.25}
                        />
                      )}
                    </g>
                  );
                })}
              </MapCanvas>
              <div className="flex gap-2 overflow-x-auto pb-1">
                {selected.segments.map((segment) => (
                  <div
                    key={`seg-${segment.event_id}`}
                    className="flex w-44 shrink-0 flex-col overflow-hidden rounded-lg border bg-card"
                  >
                    <button
                      className="relative"
                      onClick={() =>
                        openInHistory(segment.camera, segment.start_time)
                      }
                    >
                      <img
                        className="aspect-video w-full object-cover"
                        src={`${apiHost}api/events/${segment.event_id}/thumbnail.webp`}
                        alt={cameraName(segment.camera)}
                        loading="lazy"
                      />
                      <span
                        className="absolute left-1 top-1 size-3 rounded-full border border-white"
                        style={{ backgroundColor: cameraColor[segment.camera] }}
                      />
                    </button>
                    <div className="flex flex-col gap-1 p-2 text-xs">
                      <span className="font-medium">
                        {cameraName(segment.camera)}
                      </span>
                      <span className="text-muted-foreground">
                        {formatTime(segment.start_time, "time")}
                      </span>
                      {segment.reasons.length > 0 && (
                        <span className="text-muted-foreground">
                          {segment.reasons
                            .map((reason) => t(`journeys.reasons.${reason}`))
                            .join(", ")}
                        </span>
                      )}
                      {isAdmin && segment.link_id && (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="flex h-7 items-center gap-1 px-1 text-xs"
                          onClick={() => unlink(segment.link_id as string)}
                        >
                          <LuUnlink className="size-3" />
                          {t("journeys.notSame")}
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

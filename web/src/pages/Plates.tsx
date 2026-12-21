import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";
import useSWR from "swr";
import { useApiHost } from "@/api";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { useToolTime } from "@/components/video-tools/useToolTime";
import { cn } from "@/lib/utils";
import { FrigateConfig } from "@/types/frigateConfig";
import { PlateSighting, PlatesResponse } from "@/types/plates";

const ALL = "all";
const DAY_CHOICES = [1, 7, 30, 90] as const;

/**
 * Plates (fork addition): every plate read, newest first, with a summary per
 * plate. Reads come from license plate recognition and from plate zoom.
 */
export default function Plates() {
  const { t } = useTranslation(["views/plates"]);
  const formatTime = useToolTime();
  const [searchParams, setSearchParams] = useSearchParams();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const allowedCameras = useAllowedCameras();

  const query = searchParams.get("q") ?? "";
  const camera = searchParams.get("camera") ?? ALL;
  const days = Number(searchParams.get("days") ?? 30);
  const [typed, setTyped] = useState(query);

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  // search after typing stops, so each key press isn't a request
  useEffect(() => {
    if (typed === query) {
      return;
    }

    const timer = setTimeout(() => update({ q: typed }), 300);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [typed]);

  const update = (changes: Record<string, string>) => {
    const next = new URLSearchParams(searchParams);

    Object.entries(changes).forEach(([key, value]) => {
      if (!value || value === ALL) {
        next.delete(key);
      } else {
        next.set(key, value);
      }
    });

    setSearchParams(next, { replace: true });
  };

  const cameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {})
        .filter((c) => c.enabled_in_config && allowedCameras.includes(c.name))
        .sort((a, b) => a.ui.order - b.ui.order)
        .map((c) => c.name),
    [allowedCameras, config],
  );

  const { data, isLoading } = useSWR<PlatesResponse>([
    "plate-zoom/plates",
    {
      query: query || undefined,
      camera: camera === ALL ? undefined : camera,
      days,
      limit: 200,
    },
  ]);

  const cameraName = (name: string) =>
    config?.cameras[name]?.friendly_name ?? name.replaceAll("_", " ");

  return (
    <div className="flex size-full flex-col gap-3 overflow-y-auto p-3">
      <div>
        <div className="text-lg font-medium">{t("title")}</div>
        <div className="text-sm text-muted-foreground">{t("description")}</div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Input
          className="w-60"
          value={typed}
          placeholder={t("search")}
          onChange={(e) => setTyped(e.target.value)}
        />
        <Select
          value={camera}
          onValueChange={(value) => update({ camera: value })}
        >
          <SelectTrigger className="w-44">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>{t("allCameras")}</SelectItem>
            {cameras.map((name) => (
              <SelectItem key={name} value={name}>
                {cameraName(name)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select
          value={String(days)}
          onValueChange={(value) =>
            update({ days: value === "30" ? "" : value })
          }
        >
          <SelectTrigger className="w-36">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {DAY_CHOICES.map((choice) => (
              <SelectItem key={choice} value={String(choice)}>
                {t("lastDays", { count: choice })}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      {isLoading && !data ? (
        <ActivityIndicator className="mt-10 self-center" />
      ) : !data || data.plates.length === 0 ? (
        <div className="mt-10 self-center text-muted-foreground">
          {query ? t("noMatches") : t("none")}
        </div>
      ) : (
        <>
          <div className="text-sm font-medium">
            {t("platesSeen", { count: data.plates.length })}
          </div>
          <div className="flex flex-wrap gap-2">
            {data.plates.map((plate) => (
              <button
                key={plate.plate}
                type="button"
                className={cn(
                  "flex min-w-36 flex-col items-start rounded-lg border bg-card px-3 py-2 text-left hover:bg-accent",
                  query &&
                    plate.plate === query.toUpperCase() &&
                    "border-selected",
                )}
                onClick={() => {
                  setTyped(plate.plate);
                  update({ q: plate.plate });
                }}
              >
                <span className="font-mono text-base font-semibold tracking-wider">
                  {plate.plate}
                </span>
                {plate.name && (
                  <span className="text-xs text-primary-variant">
                    {plate.name}
                  </span>
                )}
                <span className="text-xs text-muted-foreground">
                  {t("timesSeen", { count: plate.count })}
                </span>
                <span className="text-xs text-muted-foreground">
                  {t("lastSeen", { time: formatTime(plate.last_seen) })}
                </span>
              </button>
            ))}
          </div>

          <div className="mt-2 flex items-center justify-between text-sm font-medium">
            <span>{t("sightings", { count: data.total })}</span>
            {query && (
              <Link
                className="text-xs text-primary underline"
                to={`/explore?recognized_license_plate=${encodeURIComponent(query.toUpperCase())}`}
              >
                {t("openInExplore")}
              </Link>
            )}
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5">
            {data.sightings.map((sighting) => (
              <SightingCard
                key={sighting.id}
                sighting={sighting}
                cameraName={cameraName(sighting.camera)}
                time={formatTime(sighting.start_time)}
              />
            ))}
          </div>
          {data.total > data.sightings.length && (
            <div className="self-center text-xs text-muted-foreground">
              {t("moreHidden", { count: data.total - data.sightings.length })}
            </div>
          )}
        </>
      )}
    </div>
  );
}

type SightingCardProps = {
  sighting: PlateSighting;
  cameraName: string;
  time: string;
};

function SightingCard({ sighting, cameraName, time }: SightingCardProps) {
  const { t } = useTranslation(["views/plates"]);
  const apiHost = useApiHost();
  const [failed, setFailed] = useState(false);

  // the plate zoom close-up of the car shows the plate best
  const image = sighting.closeup
    ? `${apiHost}api/plate-zoom/closeup/${sighting.closeup}?car=true`
    : sighting.has_snapshot
      ? `${apiHost}api/events/${sighting.id}/snapshot.jpg?crop=1&height=360`
      : `${apiHost}api/events/${sighting.id}/thumbnail.webp`;

  return (
    <Link
      to={`/explore?event_id=${sighting.id}`}
      className="flex flex-col overflow-hidden rounded-lg border bg-card hover:bg-accent"
    >
      <div className="relative flex aspect-video items-center justify-center overflow-hidden bg-black">
        {failed ? (
          <span className="text-xs text-muted-foreground">{t("noImage")}</span>
        ) : (
          <img
            className="absolute inset-0 size-full object-contain"
            src={image}
            alt={sighting.plate}
            loading="lazy"
            onError={() => setFailed(true)}
          />
        )}
      </div>
      <div className="flex flex-col gap-0.5 p-2">
        <div className="flex items-baseline justify-between gap-2">
          <span className="font-mono text-base font-semibold tracking-wider">
            {sighting.plate}
          </span>
          {sighting.score != null && (
            <span className="text-xs text-muted-foreground">
              {Math.round(sighting.score * 100)}%
            </span>
          )}
        </div>
        {sighting.name && (
          <span className="text-xs text-primary-variant">{sighting.name}</span>
        )}
        <span className="text-xs text-muted-foreground">
          {cameraName} · {time}
        </span>
        {sighting.closeup && (
          <span className="text-xs text-muted-foreground">{t("closeUp")}</span>
        )}
      </div>
    </Link>
  );
}

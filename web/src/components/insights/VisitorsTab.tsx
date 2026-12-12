import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useApiHost } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { VisitorLog } from "@/types/smartDetection";
import { useToolTime } from "@/components/video-tools/useToolTime";
import { useCameraFriendlyName, useOpenInHistory } from "./names";
import { Empty } from "./OccupancyTab";

function todayInput() {
  const date = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function durationText(seconds: number) {
  if (seconds < 60) {
    return `${Math.round(seconds)}s`;
  }

  const minutes = Math.floor(seconds / 60);
  return minutes < 60
    ? `${minutes}m ${Math.round(seconds % 60)}s`
    : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

export default function VisitorsTab() {
  const { t } = useTranslation(["views/insights"]);
  const apiHost = useApiHost();
  const formatTime = useToolTime();
  const cameraName = useCameraFriendlyName();
  const openInHistory = useOpenInHistory();
  const [day, setDay] = useState(todayInput());
  const [unknownOnly, setUnknownOnly] = useState(false);

  const range = useMemo(() => {
    const start = new Date(`${day}T00:00:00`);
    const after = start.getTime() / 1000;
    return { after, before: after + 86400 };
  }, [day]);

  const { data } = useSWR<VisitorLog>(
    `smart/visitors?after=${range.after}&before=${range.before}`,
    { refreshInterval: 30000 },
  );

  const visits = useMemo(
    () => (data?.visits ?? []).filter((visit) => !unknownOnly || !visit.known),
    [data, unknownOnly],
  );
  const known = (data?.visits ?? []).filter((visit) => visit.known).length;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-4">
        <Input
          type="date"
          className="w-44"
          value={day}
          max={todayInput()}
          onChange={(e) => setDay(e.target.value || todayInput())}
        />
        <div className="flex items-center gap-2">
          <Switch
            id="unknown-only"
            checked={unknownOnly}
            onCheckedChange={setUnknownOnly}
          />
          <Label htmlFor="unknown-only">{t("visitors.unknownOnly")}</Label>
        </div>
        {data && (
          <div className="text-sm text-muted-foreground">
            {t("visitors.summary", {
              count: data.visits.length,
              known,
              unknown: data.visits.length - known,
            })}
          </div>
        )}
      </div>
      {data && visits.length === 0 ? (
        <Empty text={t("visitors.none")} />
      ) : (
        <div className="flex flex-col gap-2">
          {visits.map((visit) => (
            <button
              key={`${visit.start}-${visit.cover_event_id}`}
              className="flex items-center gap-3 rounded-lg border bg-card p-2 text-left hover:bg-secondary"
              onClick={() => openInHistory(visit.cameras[0], visit.start - 5)}
            >
              <img
                className="size-16 rounded-md object-cover"
                src={`${apiHost}api/events/${visit.cover_event_id}/thumbnail.webp`}
                alt={t("visitors.visitor")}
                loading="lazy"
              />
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                <div className="flex items-center gap-2">
                  <span className="font-medium">
                    {visit.known
                      ? visit.names.join(", ")
                      : t("visitors.unknown")}
                  </span>
                  {visit.ongoing && (
                    <Badge variant="secondary">{t("visitors.here")}</Badge>
                  )}
                </div>
                <div className="truncate text-sm text-muted-foreground">
                  {visit.cameras.map(cameraName).join(", ")}
                  {visit.zones.length > 0 &&
                    ` · ${visit.zones.join(", ").replaceAll("_", " ")}`}
                </div>
              </div>
              <div className="flex flex-col items-end text-sm">
                <span>{formatTime(visit.start, "time")}</span>
                <span className="text-muted-foreground">
                  {durationText(visit.duration)}
                </span>
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

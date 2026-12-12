import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { useApiHost } from "@/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { Export } from "@/types/export";
import { FrigateConfig } from "@/types/frigateConfig";
import { useToolTime } from "@/components/video-tools/useToolTime";

const REEL_PREFIX = "Highlights ";

function yesterdayInput() {
  const date = new Date();
  date.setDate(date.getDate() - 1);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/**
 * Highlight reels (fork addition): stitch a day's review items into one
 * short video. Reels are saved as exports.
 */
export default function Highlights() {
  const { t } = useTranslation(["views/videoTools"]);
  const apiHost = useApiHost();
  const formatTime = useToolTime();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const allowedCameras = useAllowedCameras();
  const settings = config?.video_tools?.highlights;

  useEffect(() => {
    document.title = t("highlights.documentTitle");
  }, [t]);

  const cameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {})
        .filter(
          (camera) =>
            camera.enabled_in_config &&
            camera.record.enabled_in_config &&
            allowedCameras.includes(camera.name),
        )
        .sort((a, b) => a.ui.order - b.ui.order)
        .map((camera) => camera.name),
    [allowedCameras, config],
  );

  const [camera, setCamera] = useState<string>();
  const [day, setDay] = useState(yesterdayInput());
  const [severity, setSeverity] = useState("alert");
  const [seconds, setSeconds] = useState<number>();
  const [busy, setBusy] = useState(false);
  const selected = camera && cameras.includes(camera) ? camera : cameras[0];

  const { data: exports, mutate } = useSWR<Export[]>("exports", {
    refreshInterval: (latest: Export[] | undefined) =>
      latest?.some((e) => e.in_progress && e.name.startsWith(REEL_PREFIX))
        ? 3000
        : 0,
  });

  const reels = useMemo(
    () =>
      (exports ?? [])
        .filter((e) => e.name.startsWith(REEL_PREFIX))
        .sort((a, b) => b.date - a.date)
        .slice(0, 30),
    [exports],
  );

  const build = useCallback(async () => {
    if (!selected) {
      return;
    }

    setBusy(true);

    try {
      await axios.post(`${selected}/highlights`, {
        date: day,
        severity: severity === "both" ? ["alert", "detection"] : ["alert"],
        seconds_per_item: seconds || undefined,
      });
      toast.success(t("highlights.building"), { position: "top-center" });
      setTimeout(() => mutate(), 1500);
    } catch (error) {
      const status = axios.isAxiosError(error)
        ? error.response?.status
        : undefined;
      toast.error(
        status === 404 ? t("highlights.noItems") : t("highlights.failed"),
        { position: "top-center" },
      );
    } finally {
      setBusy(false);
    }
  }, [day, mutate, seconds, selected, severity, t]);

  return (
    <div className="flex size-full flex-col gap-4 overflow-y-auto p-3">
      <div>
        <div className="text-lg font-medium">{t("highlights.title")}</div>
        <div className="text-sm text-muted-foreground">
          {t("highlights.description")}
        </div>
        <div className="mt-1 text-xs text-muted-foreground">
          {settings?.auto
            ? t("highlights.auto", { time: settings.time })
            : t("highlights.autoOff")}
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1">
          <Label>{t("highlights.camera")}</Label>
          <Select value={selected} onValueChange={setCamera}>
            <SelectTrigger className="w-48">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {cameras.map((name) => (
                <SelectItem key={name} value={name}>
                  {name.replaceAll("_", " ")}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="reel-day">{t("highlights.day")}</Label>
          <Input
            id="reel-day"
            type="date"
            className="w-44"
            value={day}
            onChange={(e) => e.target.value && setDay(e.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1">
          <Label>{t("highlights.severity")}</Label>
          <Select value={severity} onValueChange={setSeverity}>
            <SelectTrigger className="w-56">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="alert">{t("highlights.alerts")}</SelectItem>
              <SelectItem value="both">
                {t("highlights.alertsAndDetections")}
              </SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="reel-seconds">{t("highlights.secondsPerItem")}</Label>
          <Input
            id="reel-seconds"
            type="number"
            min={2}
            max={60}
            className="w-28"
            placeholder={String(settings?.seconds_per_item ?? 8)}
            value={seconds ?? ""}
            onChange={(e) =>
              setSeconds(e.target.value ? Number(e.target.value) : undefined)
            }
          />
        </div>
        <Button
          variant="select"
          disabled={busy || !selected}
          onClick={build}
          data-testid="build-reel"
        >
          {t("highlights.build")}
        </Button>
      </div>

      <section className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <div className="text-sm font-medium">{t("highlights.reels")}</div>
          <Button size="sm" asChild>
            <Link to="/export">{t("highlights.openExports")}</Link>
          </Button>
        </div>
        {reels.length === 0 ? (
          <div className="text-sm text-muted-foreground">
            {t("highlights.noReels")}
          </div>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {reels.map((reel) => (
              <div
                key={reel.id}
                className="flex flex-col gap-1 rounded-lg bg-secondary p-2"
              >
                {reel.in_progress ? (
                  <div className="flex aspect-video items-center justify-center rounded-md bg-background text-sm text-muted-foreground">
                    {t("highlights.inProgress")}
                  </div>
                ) : (
                  <video
                    className="aspect-video w-full rounded-md bg-black"
                    controls
                    preload="none"
                    poster={`${apiHost}${reel.thumb_path.replace("/media/frigate/", "")}`}
                    src={`${apiHost}${reel.video_path.replace("/media/frigate/", "")}`}
                  />
                )}
                <div className="truncate text-sm">{reel.name}</div>
                <div className="text-xs text-muted-foreground">
                  {formatTime(reel.date)}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

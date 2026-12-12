import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import useSWR from "swr";
import { LuDownload, LuHistory, LuPlay, LuSquare } from "react-icons/lu";
import { useApiHost } from "@/api";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { cn } from "@/lib/utils";
import { FrigateConfig } from "@/types/frigateConfig";
import { RecordingStartingPoint } from "@/types/record";
import { AudioReviewData } from "@/types/videoTools";
import { useToolTime } from "@/components/video-tools/useToolTime";

const BUCKET_SECONDS = 300;
const QUIET_DBFS = -90;
// extra audio played around a heard sound or loud moment
const PADDING_SECONDS = 3;

type Clip = { key: string; start: number; end: number };

function todayInput() {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function dayRange(day: string) {
  const start = new Date(`${day}T00:00:00`);
  const end = new Date(start);
  end.setDate(end.getDate() + 1);
  return {
    after: start.getTime() / 1000,
    before: Math.min(end.getTime() / 1000, Date.now() / 1000),
  };
}

/**
 * Audio review (fork addition): a day's loudness at a glance, the sounds
 * Frigate recognized, and loud moments, each playable as audio only.
 */
export default function AudioReview() {
  const { t } = useTranslation(["views/videoTools", "audio"]);
  const apiHost = useApiHost();
  const navigate = useNavigate();
  const formatTime = useToolTime();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const allowedCameras = useAllowedCameras();

  useEffect(() => {
    document.title = t("audio.documentTitle");
  }, [t]);

  const cameras = useMemo(() => {
    const list = Object.values(config?.cameras ?? {}).filter(
      (camera) =>
        camera.enabled_in_config &&
        camera.record.enabled_in_config &&
        allowedCameras.includes(camera.name),
    );
    const withAudio = list.filter((camera) => camera.audio.enabled_in_config);
    return (withAudio.length ? withAudio : list)
      .sort((a, b) => a.ui.order - b.ui.order)
      .map((camera) => camera.name);
  }, [allowedCameras, config]);

  const [camera, setCamera] = useState<string>();
  const [day, setDay] = useState(todayInput());
  const [threshold, setThreshold] = useState(-30);
  const [label, setLabel] = useState<string>();
  const [playing, setPlaying] = useState<Clip>();
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const selected = camera && cameras.includes(camera) ? camera : cameras[0];
  const range = useMemo(() => dayRange(day), [day]);

  const { data, isLoading } = useSWR<AudioReviewData>(
    selected && range.before > range.after
      ? [
          `${selected}/audio/review`,
          {
            after: Math.floor(range.after),
            before: Math.ceil(range.before),
            bucket: BUCKET_SECONDS,
            threshold,
          },
        ]
      : null,
  );

  const labels = useMemo(
    () =>
      Array.from(new Set(data?.sounds.flatMap((sound) => sound.labels) ?? [])),
    [data],
  );

  const sounds = useMemo(
    () =>
      (data?.sounds ?? []).filter(
        (sound) => !label || sound.labels.includes(label),
      ),
    [data, label],
  );

  const clipUrl = useCallback(
    (clip: Clip, download = false) =>
      `${apiHost}api/${selected}/start/${Math.floor(clip.start)}/end/${Math.ceil(clip.end)}/audio.m4a${download ? "?download=true" : ""}`,
    [apiHost, selected],
  );

  const play = useCallback(
    (clip: Clip) => {
      const audio = audioRef.current;

      if (!audio) {
        return;
      }

      if (playing?.key === clip.key) {
        audio.pause();
        setPlaying(undefined);
        return;
      }

      audio.src = clipUrl(clip);
      audio.play().catch(() => setPlaying(undefined));
      setPlaying(clip);
    },
    [clipUrl, playing],
  );

  const openInHistory = useCallback(
    (start: number) => {
      navigate("/review", {
        state: {
          severity: "alert",
          recording: {
            camera: selected,
            startTime: start,
            severity: "alert",
          } as RecordingStartingPoint,
        },
      });
    },
    [navigate, selected],
  );

  // bars for every bucket of the day, quiet where nothing was recorded
  const bars = useMemo(() => {
    const levels = new Map(
      (data?.timeline ?? []).map((point) => [point.time, point.dBFS]),
    );
    const count = Math.ceil((range.before - range.after) / BUCKET_SECONDS);
    return Array.from({ length: Math.max(count, 0) }, (_, i) => {
      const time = range.after + i * BUCKET_SECONDS;
      return { time, level: levels.get(time) };
    });
  }, [data, range]);

  const clipRow = (
    key: string,
    start: number,
    end: number | null,
    title: string,
    detail?: string,
  ) => {
    const clip = {
      key,
      start: start - PADDING_SECONDS,
      end: (end ?? start + 10) + PADDING_SECONDS,
    };

    return (
      <div
        key={key}
        className="flex items-center justify-between gap-2 rounded-md bg-secondary px-3 py-2"
      >
        <div className="min-w-0">
          <div className="truncate text-sm">{title}</div>
          <div className="text-xs text-muted-foreground">
            {formatTime(start, "time")}
            {detail ? ` · ${detail}` : ""}
          </div>
        </div>
        <div className="flex shrink-0 gap-1">
          <Button
            size="sm"
            aria-label={
              playing?.key === key ? t("audio.stop") : t("audio.play")
            }
            onClick={() => play(clip)}
          >
            {playing?.key === key ? (
              <LuSquare className="size-4" />
            ) : (
              <LuPlay className="size-4" />
            )}
          </Button>
          <Button
            size="sm"
            aria-label={t("audio.openInHistory")}
            onClick={() => openInHistory(start)}
          >
            <LuHistory className="size-4" />
          </Button>
          <Button size="sm" aria-label={t("audio.download")} asChild>
            <a href={clipUrl(clip, true)} download>
              <LuDownload className="size-4" />
            </a>
          </Button>
        </div>
      </div>
    );
  };

  return (
    <div className="flex size-full flex-col gap-4 overflow-y-auto p-3">
      <audio
        ref={audioRef}
        className="hidden"
        onEnded={() => setPlaying(undefined)}
      />
      <div className="flex flex-wrap items-end gap-3">
        <div className="text-lg font-medium">{t("audio.title")}</div>
        {cameras.length > 0 && (
          <Select value={selected} onValueChange={setCamera}>
            <SelectTrigger className="w-48" aria-label={t("audio.camera")}>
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
        )}
        <Input
          type="date"
          className="w-44"
          aria-label={t("audio.day")}
          value={day}
          max={todayInput()}
          onChange={(e) => e.target.value && setDay(e.target.value)}
        />
      </div>

      {cameras.length === 0 && (
        <div className="text-muted-foreground">{t("audio.noAudioCameras")}</div>
      )}

      {isLoading && <ActivityIndicator />}

      {data && (
        <>
          <section className="flex flex-col gap-1">
            <div className="text-sm font-medium">{t("audio.loudness")}</div>
            <div className="text-xs text-muted-foreground">
              {t("audio.loudnessHint", { minutes: BUCKET_SECONDS / 60 })}
            </div>
            {data.timeline.length === 0 ? (
              <div className="py-4 text-sm text-muted-foreground">
                {t("audio.noLevels")}
              </div>
            ) : (
              <div
                className="flex h-28 items-end gap-px rounded-md bg-secondary p-1"
                data-testid="loudness-chart"
              >
                {bars.map((bar) => {
                  const height =
                    bar.level === undefined
                      ? 0
                      : Math.max(
                          2,
                          ((bar.level - QUIET_DBFS) / -QUIET_DBFS) * 100,
                        );
                  const key = `bar-${bar.time}`;
                  return (
                    <button
                      key={bar.time}
                      type="button"
                      title={`${formatTime(bar.time, "time")}${bar.level !== undefined ? ` · ${bar.level} dBFS` : ""}`}
                      className="flex h-full flex-1 items-end"
                      disabled={bar.level === undefined}
                      onClick={() =>
                        play({
                          key,
                          start: bar.time,
                          end: bar.time + BUCKET_SECONDS,
                        })
                      }
                    >
                      <span
                        className={cn(
                          "w-full rounded-sm",
                          bar.level !== undefined && bar.level >= threshold
                            ? "bg-severity_alert"
                            : "bg-selected/70",
                          playing?.key === key && "bg-primary",
                        )}
                        style={{ height: `${height}%` }}
                      />
                    </button>
                  );
                })}
              </div>
            )}
          </section>

          <section className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <div className="text-sm font-medium">{t("audio.heard")}</div>
              {labels.length > 0 && (
                <>
                  <Button
                    size="sm"
                    variant={label ? "default" : "select"}
                    onClick={() => setLabel(undefined)}
                  >
                    {t("audio.allLabels")}
                  </Button>
                  {labels.map((name) => (
                    <Button
                      key={name}
                      size="sm"
                      variant={label === name ? "select" : "default"}
                      onClick={() => setLabel(name)}
                    >
                      {t(name, { ns: "audio", defaultValue: name })}
                    </Button>
                  ))}
                </>
              )}
            </div>
            {sounds.length === 0 ? (
              <div className="text-sm text-muted-foreground">
                {t("audio.noSounds")}
              </div>
            ) : (
              sounds.map((sound) =>
                clipRow(
                  `sound-${sound.id}`,
                  sound.start_time,
                  sound.end_time,
                  sound.labels
                    .map((name) => t(name, { ns: "audio", defaultValue: name }))
                    .join(", "),
                  sound.objects.join(", "),
                ),
              )
            )}
          </section>

          <section className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-4">
              <div className="text-sm font-medium">{t("audio.loud")}</div>
              <div className="flex w-64 items-center gap-2">
                <span className="whitespace-nowrap text-xs text-muted-foreground">
                  {t("audio.threshold")}
                </span>
                <Slider
                  min={-80}
                  max={-5}
                  step={5}
                  value={[threshold]}
                  onValueChange={(value) => setThreshold(value[0])}
                />
                <span className="w-16 text-xs">{threshold} dBFS</span>
              </div>
            </div>
            {data.loud.length === 0 ? (
              <div className="text-sm text-muted-foreground">
                {t("audio.noLoud")}
              </div>
            ) : (
              data.loud.map((period) =>
                clipRow(
                  `loud-${period.start_time}`,
                  period.start_time,
                  period.end_time,
                  `${period.peak} dBFS`,
                ),
              )
            )}
          </section>
        </>
      )}
    </div>
  );
}

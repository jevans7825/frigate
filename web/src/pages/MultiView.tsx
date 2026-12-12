import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router-dom";
import useSWR from "swr";
import { IoMdArrowRoundBack } from "react-icons/io";
import DynamicVideoPlayer from "@/components/player/dynamic/DynamicVideoPlayer";
import { DynamicVideoController } from "@/components/player/dynamic/DynamicVideoController";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { DetailStreamProvider } from "@/context/detail-stream-context";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { useCameraPreviews } from "@/hooks/use-camera-previews";
import { cn } from "@/lib/utils";
import { FrigateConfig } from "@/types/frigateConfig";
import { TimeRange } from "@/types/timeline";
import { useToolTime } from "@/components/video-tools/useToolTime";

const HOUR = 3600;
// how far a follower may drift from the main camera before it is re-seeked
const MAX_DRIFT_S = 1.0;
const SYNC_INTERVAL_MS = 750;

function hourRange(timestamp: number): TimeRange {
  const after = Math.floor(timestamp / HOUR) * HOUR;
  return { after, before: Math.min(after + HOUR, Date.now() / 1000) };
}

function toLocalInput(timestamp: number) {
  const date = new Date(timestamp * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

/**
 * Multi-angle player (fork addition): plays the same moment from several
 * cameras side by side. One camera is the main one; the others follow its
 * play, pause, and seeks.
 *
 * Query parameters:
 *   cameras  comma separated camera names (default: every camera)
 *   t        start time as a unix timestamp (default: five minutes ago)
 */
export default function MultiView() {
  const { t } = useTranslation(["views/videoTools", "common"]);
  const navigate = useNavigate();
  const formatTime = useToolTime();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const allowedCameras = useAllowedCameras();
  const [searchParams, setSearchParams] = useSearchParams();

  useEffect(() => {
    document.title = t("multiview.documentTitle");
  }, [t]);

  const recordingCameras = useMemo(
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

  const cameras = useMemo(() => {
    const requested = searchParams.get("cameras")?.split(",") ?? [];
    const valid = requested.filter((name) => recordingCameras.includes(name));
    return valid.length ? valid : recordingCameras.slice(0, 4);
  }, [recordingCameras, searchParams]);

  const initialTime = useMemo(() => {
    const value = Number(searchParams.get("t"));
    return value > 0 ? value : Date.now() / 1000 - 300;
    // only the first value matters; later seeks don't rewrite the url
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [chunk, setChunk] = useState<TimeRange>(() => hourRange(initialTime));
  const [anchor, setAnchor] = useState<number>(initialTime);
  const [leader, setLeader] = useState<string>();
  const [currentTime, setCurrentTime] = useState(initialTime);
  const controllers = useRef<Record<string, DynamicVideoController>>({});
  const playerTimes = useRef<Record<string, number>>({});

  const mainCamera = leader && cameras.includes(leader) ? leader : cameras[0];
  const previews = useCameraPreviews(chunk, { camera: "all" });

  const jumpTo = useCallback((timestamp: number) => {
    setChunk(hourRange(timestamp));
    setAnchor(timestamp);
    setCurrentTime(timestamp);
  }, []);

  const toggleCamera = useCallback(
    (name: string) => {
      const next = cameras.includes(name)
        ? cameras.filter((c) => c !== name)
        : [...cameras, name];

      if (!next.length) {
        return;
      }

      // new players start where the main camera is now
      setAnchor(currentTime);
      setSearchParams(
        { cameras: next.join(","), t: String(Math.floor(currentTime)) },
        { replace: true },
      );
    },
    [cameras, currentTime, setSearchParams],
  );

  // followers chase the main camera: same play state, within MAX_DRIFT_S
  useEffect(() => {
    const interval = setInterval(() => {
      const main = controllers.current[mainCamera];
      const mainTime = playerTimes.current[mainCamera];

      if (!main || mainTime === undefined) {
        return;
      }

      const playing = main.isPlaying();

      cameras.forEach((name) => {
        const follower = controllers.current[name];

        if (name === mainCamera || !follower) {
          return;
        }

        const drift = Math.abs((playerTimes.current[name] ?? 0) - mainTime);

        if (playing) {
          if (!follower.isPlaying() || drift > MAX_DRIFT_S) {
            follower.seekToTimestamp(mainTime, true);
          }
        } else if (follower.isPlaying() || drift > 0.3) {
          follower.seekToTimestamp(mainTime, false);
        }
      });
    }, SYNC_INTERVAL_MS);

    return () => clearInterval(interval);
  }, [cameras, mainCamera]);

  const onClipEnded = useCallback(() => {
    const next = chunk.before;

    if (next < Date.now() / 1000 - 5) {
      jumpTo(next);
    }
  }, [chunk, jumpTo]);

  const columns = cameras.length <= 1 ? 1 : cameras.length <= 4 ? 2 : 3;

  if (!config) {
    return null;
  }

  return (
    <DetailStreamProvider
      isDetailMode={false}
      currentTime={currentTime}
      camera={mainCamera}
    >
      <div className="flex size-full flex-col gap-2 p-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              className="flex items-center gap-2 rounded-lg"
              aria-label={t("multiview.back")}
              onClick={() => navigate(-1)}
            >
              <IoMdArrowRoundBack className="size-5 text-secondary-foreground" />
            </Button>
            <div className="text-lg font-medium">{t("multiview.title")}</div>
            <div className="text-sm text-muted-foreground">
              {formatTime(currentTime)}
            </div>
          </div>
          <div className="flex items-center gap-2">
            <label className="text-sm text-muted-foreground" htmlFor="mv-jump">
              {t("multiview.jumpTo")}
            </label>
            <Input
              id="mv-jump"
              type="datetime-local"
              step={1}
              className="w-56"
              value={toLocalInput(anchor)}
              onChange={(e) => {
                const value = new Date(e.target.value).getTime() / 1000;

                if (!isNaN(value)) {
                  jumpTo(value);
                }
              }}
            />
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <span className="mr-1 text-sm text-muted-foreground">
            {t("multiview.cameras")}
          </span>
          {recordingCameras.map((name) => (
            <Button
              key={name}
              size="sm"
              variant={cameras.includes(name) ? "select" : "default"}
              onClick={() => toggleCamera(name)}
            >
              {name.replaceAll("_", " ")}
            </Button>
          ))}
        </div>
        <div className="text-xs text-muted-foreground">
          {t("multiview.makeLeader")}
        </div>
        {cameras.length === 0 ? (
          <div className="p-8 text-center text-muted-foreground">
            {t("multiview.noCameras")}
          </div>
        ) : (
          <div
            className="grid min-h-0 flex-1 gap-2 overflow-auto"
            style={{
              gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
            }}
          >
            {cameras.map((name) => (
              <div
                key={name}
                data-testid={`multiview-${name}`}
                className={cn(
                  "relative flex aspect-video flex-col overflow-hidden rounded-lg border-2",
                  name === mainCamera
                    ? "border-selected"
                    : "cursor-pointer border-transparent",
                )}
                onClickCapture={(e) => {
                  if (name !== mainCamera) {
                    // the first click only picks the main camera
                    e.stopPropagation();
                    e.preventDefault();
                    setLeader(name);
                  }
                }}
              >
                <div className="absolute left-2 top-2 z-30 rounded bg-black/60 px-2 py-0.5 text-xs text-white">
                  {name.replaceAll("_", " ")}
                  {name === mainCamera && ` · ${t("multiview.leader")}`}
                </div>
                <DynamicVideoPlayer
                  camera={name}
                  timeRange={chunk}
                  cameraPreviews={previews ?? []}
                  startTimestamp={anchor}
                  isScrubbing={false}
                  hotKeys={name === mainCamera}
                  supportsFullscreen={false}
                  fullscreen={false}
                  onControllerReady={(controller) => {
                    controllers.current[name] = controller;
                  }}
                  onTimestampUpdate={(timestamp) => {
                    playerTimes.current[name] = timestamp;

                    if (name === mainCamera) {
                      setCurrentTime(timestamp);
                    }
                  }}
                  onClipEnded={name === mainCamera ? onClipEnded : undefined}
                  onSeekToTime={(timestamp) => {
                    if (name === mainCamera) {
                      jumpTo(timestamp);
                    }
                  }}
                  setFullResolution={() => {}}
                  toggleFullscreen={() => {}}
                />
              </div>
            ))}
          </div>
        )}
      </div>
    </DetailStreamProvider>
  );
}

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router-dom";
import useSWR from "swr";
import { IoMdArrowRoundBack } from "react-icons/io";
import {
  LuArrowRight,
  LuChevronLeft,
  LuChevronRight,
  LuGripVertical,
} from "react-icons/lu";
import { TbFocusCentered } from "react-icons/tb";
import RecordedFollowFrame from "@/components/smart-detection/RecordedFollowFrame";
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
import { Journey } from "@/types/propertyMap";
import { getTranslatedLabel } from "@/utils/i18n";
import { useToolTime } from "@/components/video-tools/useToolTime";

const HOUR = 3600;
// how far a follower may drift from the main camera before it is re-seeked
const MAX_DRIFT_S = 1.0;
const SYNC_INTERVAL_MS = 750;
// the last camera selection and order, used when the url names none
const SAVED_CAMERAS_KEY = "multiview-cameras";

function savedCameras(): string[] {
  try {
    return (localStorage.getItem(SAVED_CAMERAS_KEY) ?? "")
      .split(",")
      .filter(Boolean);
  } catch {
    return [];
  }
}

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
 *   journey  a tracked object id; plays that object's cross-camera journey,
 *            following it on each camera and spotlighting where it is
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

  // fork addition: a journey followed across cameras
  const journeyId = searchParams.get("journey");
  const { data: journey } = useSWR<Journey>(
    journeyId ? `property-map/journeys/${journeyId}` : null,
    { revalidateOnFocus: false },
  );
  const journeyIds = useMemo(
    () => journey?.segments.map((segment) => segment.event_id),
    [journey],
  );

  const cameras = useMemo(() => {
    const requested =
      searchParams.get("cameras")?.split(",") ??
      (journey ? [...new Set(journey.cameras)] : savedCameras());
    const valid = requested.filter((name) => recordingCameras.includes(name));
    return valid.length ? valid : recordingCameras.slice(0, 4);
  }, [journey, recordingCameras, searchParams]);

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

  const showCameras = useCallback(
    (next: string[]) => {
      if (!next.length) {
        return;
      }

      try {
        localStorage.setItem(SAVED_CAMERAS_KEY, next.join(","));
      } catch {
        // private browsing; the order still lives in the url
      }

      // new players start where the main camera is now
      setAnchor(currentTime);
      setSearchParams(
        { cameras: next.join(","), t: String(Math.floor(currentTime)) },
        { replace: true },
      );
    },
    [currentTime, setSearchParams],
  );

  const toggleCamera = useCallback(
    (name: string) =>
      showCameras(
        cameras.includes(name)
          ? cameras.filter((c) => c !== name)
          : [...cameras, name],
      ),
    [cameras, showCameras],
  );

  // put the camera at index `from` where the camera at index `to` is
  const moveCamera = useCallback(
    (from: number, to: number) => {
      if (from === to || to < 0 || to >= cameras.length) {
        return;
      }

      const next = [...cameras];
      const [moved] = next.splice(from, 1);
      next.splice(to, 0, moved);
      showCameras(next);
    },
    [cameras, showCameras],
  );

  // cameras whose video follows a person (virtual PTZ)
  const [following, setFollowing] = useState<string[]>([]);

  // a journey is followed on every camera it crosses
  useEffect(() => {
    if (journey) {
      setFollowing([...new Set(journey.cameras)]);
    }
  }, [journey]);

  // the camera the journey is on at the current time, with a little slack
  // either side so the spotlight doesn't flicker between cameras
  const journeyCamera = useMemo(() => {
    const segment = journey?.segments.find(
      (s) =>
        currentTime >= s.start_time - 1 &&
        currentTime <= (s.end_time ?? Date.now() / 1000) + 1,
    );
    return segment?.camera;
  }, [currentTime, journey]);
  const toggleFollow = useCallback(
    (name: string) =>
      setFollowing((current) =>
        current.includes(name)
          ? current.filter((c) => c !== name)
          : [...current, name],
      ),
    [],
  );
  const getTimes = useMemo(
    () =>
      Object.fromEntries(
        cameras.map((name) => [name, () => playerTimes.current[name]]),
      ),
    [cameras],
  );

  const [dragging, setDragging] = useState<number>();
  const [dropTarget, setDropTarget] = useState<number>();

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
        {journey && (
          <div
            className="flex flex-wrap items-center gap-1"
            data-testid="multiview-journey"
          >
            <span className="mr-1 text-sm text-muted-foreground">
              {t("multiview.journey", {
                name:
                  journey.names.join(", ") || getTranslatedLabel(journey.label),
              })}
            </span>
            {journey.segments.map((segment, index) => (
              <span key={segment.event_id} className="flex items-center gap-1">
                {index > 0 && (
                  <LuArrowRight className="size-3 text-muted-foreground" />
                )}
                <Button
                  size="sm"
                  variant={
                    segment.camera === journeyCamera ? "select" : "default"
                  }
                  onClick={() => jumpTo(segment.start_time - 2)}
                >
                  {segment.camera.replaceAll("_", " ")}
                  {" · "}
                  {formatTime(segment.start_time, "time")}
                </Button>
              </span>
            ))}
          </div>
        )}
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
            className="grid min-h-0 flex-1 content-start gap-2 overflow-auto"
            style={{
              gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
              // rows as tall as their 16:9 tiles, so tiles never overlap
              gridAutoRows: "max-content",
            }}
          >
            {cameras.map((name, index) => (
              <div
                key={name}
                data-testid={`multiview-${name}`}
                className={cn(
                  "relative flex aspect-video flex-col overflow-hidden rounded-lg border-2",
                  name === mainCamera
                    ? "border-selected"
                    : "cursor-pointer border-transparent",
                  dropTarget === index &&
                    dragging !== index &&
                    "ring-4 ring-primary/60",
                  dragging === index && "opacity-50",
                  name === journeyCamera && "ring-4 ring-green-500",
                )}
                style={
                  // the journey's camera moves to the front, full width
                  journey && name === journeyCamera
                    ? { order: -1, gridColumn: "1 / -1" }
                    : undefined
                }
                onDragOver={(e) => {
                  if (dragging !== undefined) {
                    e.preventDefault();
                    setDropTarget(index);
                  }
                }}
                onDragLeave={() =>
                  setDropTarget((target) =>
                    target === index ? undefined : target,
                  )
                }
                onDrop={(e) => {
                  e.preventDefault();

                  if (dragging !== undefined) {
                    moveCamera(dragging, index);
                  }

                  setDragging(undefined);
                  setDropTarget(undefined);
                }}
                onClickCapture={(e) => {
                  // the move buttons and drag handle are not a pick
                  if (
                    (e.target as HTMLElement).closest("[data-multiview-handle]")
                  ) {
                    return;
                  }

                  if (name !== mainCamera) {
                    // the first click only picks the main camera
                    e.stopPropagation();
                    e.preventDefault();
                    setLeader(name);
                  }
                }}
              >
                <div
                  className="absolute left-2 top-2 z-30 flex cursor-grab items-center gap-1 rounded bg-black/60 px-1 py-0.5 text-xs text-white active:cursor-grabbing"
                  draggable
                  title={t("multiview.dragToMove")}
                  data-testid={`multiview-handle-${name}`}
                  data-multiview-handle
                  onDragStart={(e) => {
                    e.dataTransfer.effectAllowed = "move";
                    e.dataTransfer.setData("text/plain", name);
                    setDragging(index);
                  }}
                  onDragEnd={() => {
                    setDragging(undefined);
                    setDropTarget(undefined);
                  }}
                >
                  <LuGripVertical className="size-3.5" />
                  <span className="px-1">
                    {name.replaceAll("_", " ")}
                    {name === mainCamera && ` · ${t("multiview.leader")}`}
                  </span>
                  <button
                    className={cn(
                      "rounded px-1 hover:bg-white/20",
                      following.includes(name) && "bg-selected",
                    )}
                    aria-label={t("multiview.follow", { camera: name })}
                    aria-pressed={following.includes(name)}
                    title={t("multiview.follow", { camera: name })}
                    onClick={() => toggleFollow(name)}
                  >
                    <TbFocusCentered className="size-3.5" />
                  </button>
                  {index > 0 && (
                    <button
                      className="rounded px-1 hover:bg-white/20"
                      aria-label={t("multiview.moveEarlier", { camera: name })}
                      onClick={() => moveCamera(index, index - 1)}
                    >
                      <LuChevronLeft className="size-3.5" />
                    </button>
                  )}
                  {index < cameras.length - 1 && (
                    <button
                      className="rounded px-1 hover:bg-white/20"
                      aria-label={t("multiview.moveLater", { camera: name })}
                      onClick={() => moveCamera(index, index + 1)}
                    >
                      <LuChevronRight className="size-3.5" />
                    </button>
                  )}
                </div>
                <RecordedFollowFrame
                  camera={name}
                  enabled={following.includes(name)}
                  timeRange={chunk}
                  getTime={getTimes[name]}
                  onlyIds={journeyIds}
                >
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
                </RecordedFollowFrame>
              </div>
            ))}
          </div>
        )}
      </div>
    </DetailStreamProvider>
  );
}

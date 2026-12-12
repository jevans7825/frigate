import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { FaArrowLeft, FaCompress, FaExpand } from "react-icons/fa";
import { LuMail, LuTrash2 } from "react-icons/lu";
import LivePlayer from "@/components/player/LivePlayer";
import { Button } from "@/components/ui/button";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { useCameraActivity } from "@/hooks/use-camera-activity";
import useCameraLiveMode from "@/hooks/use-camera-live-mode";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { use24HourTime } from "@/hooks/use-date-utils";
import { cn } from "@/lib/utils";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import { HouseholdStatus } from "@/types/household";
import { LivePlayerError } from "@/types/live";

// how long the controls stay visible after the screen is touched
const CONTROLS_TIMEOUT_MS = 4000;

/**
 * Wall and tablet display: every camera full screen with no menus, kept
 * awake, with the busiest camera spotlighted and household banners on top.
 *
 * Query parameters:
 *   group      camera group to show (default: dashboard cameras)
 *   cycle      seconds per camera to show one camera at a time (default: grid)
 *   spotlight  "0" to keep the layout still when something happens
 */
export default function Wall() {
  const { t } = useTranslation(["views/wall"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const [searchParams] = useSearchParams();
  const group = searchParams.get("group");
  const cycleSeconds = Number(searchParams.get("cycle") ?? 0) || 0;
  const spotlight = searchParams.get("spotlight") !== "0";
  const allowedCameras = useAllowedCameras();

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  const cameras = useMemo<CameraConfig[]>(() => {
    if (!config) {
      return [];
    }

    const groupCameras =
      group && group !== "default"
        ? config.camera_groups[group]?.cameras
        : null;

    return Object.values(config.cameras)
      .filter((camera) => camera.enabled_in_config)
      .filter((camera) =>
        groupCameras ? groupCameras.includes(camera.name) : camera.ui.dashboard,
      )
      .filter((camera) => allowedCameras.includes(camera.name))
      .sort((a, b) => a.ui.order - b.ui.order);
  }, [config, group, allowedCameras]);

  useWakeLock();
  const { controlsVisible, showControls } = useAutoHideControls();
  const { isFullscreen, toggleFullscreen } = useFullscreen();

  // cameras with moving objects right now, in the order they became active
  const [activeCameras, setActiveCameras] = useState<string[]>([]);
  const onActivity = useCallback((camera: string, active: boolean) => {
    setActiveCameras((current) => {
      if (active) {
        return current.includes(camera) ? current : [...current, camera];
      }

      return current.includes(camera)
        ? current.filter((name) => name !== camera)
        : current;
    });
  }, []);

  const focusCamera = spotlight ? activeCameras[0] : undefined;

  // one camera at a time when cycling; a spotlighted camera holds the screen
  const [cycleIndex, setCycleIndex] = useState(0);
  useEffect(() => {
    if (!cycleSeconds || focusCamera || cameras.length < 2) {
      return;
    }

    const timer = setInterval(
      () => setCycleIndex((index) => (index + 1) % cameras.length),
      cycleSeconds * 1000,
    );
    return () => clearInterval(timer);
  }, [cycleSeconds, focusCamera, cameras.length]);

  const shownCamera = cycleSeconds
    ? (focusCamera ?? cameras[cycleIndex % Math.max(cameras.length, 1)]?.name)
    : undefined;

  const activeStreams = useMemo(() => {
    const streams: { [camera: string]: string } = {};
    cameras.forEach((camera) => {
      streams[camera.name] = Object.values(camera.live.streams)[0] ?? "";
    });
    return streams;
  }, [cameras]);

  const { preferredLiveModes, setPreferredLiveModes, resetPreferredLiveMode } =
    useCameraLiveMode(cameras, true, activeStreams);

  const handleError = useCallback(
    (camera: string, error: LivePlayerError) => {
      setPreferredLiveModes((modes) => ({
        ...modes,
        [camera]:
          error === "mse-decode" || error === "mse-codec" ? "webrtc" : "jsmpeg",
      }));
    },
    [setPreferredLiveModes],
  );

  const columns = Math.ceil(Math.sqrt(Math.max(cameras.length, 1)));

  if (!config) {
    return null;
  }

  return (
    <div
      className="relative size-full overflow-hidden bg-black"
      onPointerMove={showControls}
      onPointerDown={showControls}
    >
      {cameras.length === 0 ? (
        <div className="flex size-full items-center justify-center text-white/70">
          {t("noCameras")}
        </div>
      ) : (
        <div
          className="grid size-full gap-1"
          style={
            shownCamera
              ? undefined
              : { gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }
          }
        >
          {cameras.map((camera) => {
            const isFocused = camera.name === focusCamera;
            const hidden =
              shownCamera !== undefined && shownCamera !== camera.name;

            return (
              <WallCell
                key={camera.name}
                camera={camera}
                className={cn(
                  "relative min-h-0 overflow-hidden",
                  hidden && "hidden",
                  !shownCamera &&
                    isFocused &&
                    columns > 1 &&
                    "order-first col-span-2 row-span-2",
                  !shownCamera && isFocused && "ring-2 ring-selected",
                )}
                streamName={activeStreams[camera.name]}
                preferredLiveMode={preferredLiveModes[camera.name] ?? "mse"}
                onActivity={onActivity}
                onError={handleError}
                onResetLiveMode={resetPreferredLiveMode}
              />
            );
          })}
        </div>
      )}

      <Clock config={config} />
      <HouseholdBanners />

      <div
        className={cn(
          "absolute left-3 top-3 flex gap-2 transition-opacity duration-500",
          controlsVisible ? "opacity-100" : "pointer-events-none opacity-0",
        )}
      >
        <Button asChild size="sm" variant="secondary" aria-label={t("exit")}>
          <Link to="/">
            <FaArrowLeft className="mr-2 size-3" />
            {t("exit")}
          </Link>
        </Button>
        {document.fullscreenEnabled && (
          <Button
            size="sm"
            variant="secondary"
            aria-label={isFullscreen ? t("exitFullscreen") : t("fullscreen")}
            onClick={toggleFullscreen}
          >
            {isFullscreen ? (
              <FaCompress className="size-3" />
            ) : (
              <FaExpand className="size-3" />
            )}
          </Button>
        )}
      </div>
    </div>
  );
}

type WallCellProps = {
  camera: CameraConfig;
  className?: string;
  streamName: string;
  preferredLiveMode: ReturnType<
    typeof useCameraLiveMode
  >["preferredLiveModes"][string];
  onActivity: (camera: string, active: boolean) => void;
  onError: (camera: string, error: LivePlayerError) => void;
  onResetLiveMode: (camera: string) => void;
};

function WallCell({
  camera,
  className,
  streamName,
  preferredLiveMode,
  onActivity,
  onError,
  onResetLiveMode,
}: WallCellProps) {
  const { activeTracking } = useCameraActivity(camera);

  useEffect(() => {
    onActivity(camera.name, activeTracking);
  }, [camera.name, activeTracking, onActivity]);

  useEffect(
    () => () => onActivity(camera.name, false),
    [camera.name, onActivity],
  );

  return (
    <div className={className}>
      <LivePlayer
        className="size-full bg-black"
        cameraConfig={camera}
        streamName={streamName}
        preferredLiveMode={preferredLiveMode}
        autoLive
        showStillWithoutActivity
        alwaysShowCameraName
        useWebGL={false}
        playInBackground={false}
        windowVisible
        onError={(error) => onError(camera.name, error)}
        onResetLiveMode={() => onResetLiveMode(camera.name)}
      />
    </div>
  );
}

function Clock({ config }: { config: FrigateConfig }) {
  const [now, setNow] = useState(new Date());
  const hour12 = !use24HourTime(config);

  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 10000);
    return () => clearInterval(timer);
  }, []);

  return (
    <div className="pointer-events-none absolute right-4 top-3 rounded-md bg-black/50 px-3 py-1 text-2xl font-semibold tabular-nums text-white">
      {now.toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
        hour12,
      })}
    </div>
  );
}

/** Mail's here and bin night banners, for admins with those helpers on. */
function HouseholdBanners() {
  const { t } = useTranslation(["views/wall"]);
  const isAdmin = useIsAdmin();
  const { data: status, mutate } = useSWR<HouseholdStatus>(
    isAdmin ? "household/status" : null,
    { refreshInterval: 30000, shouldRetryOnError: false },
  );

  const act = useCallback(
    async (path: string) => {
      try {
        await axios.post(path);
        await mutate();
      } catch {
        toast.error(t("actionFailed"), { position: "top-center" });
      }
    },
    [mutate, t],
  );

  const mail = status?.mail;
  const bins = status?.bin_night;
  const mailWaiting = mail?.enabled && mail.state === "delivered";
  const binsDue = bins?.enabled && bins.state === "due";

  if (!mailWaiting && !binsDue) {
    return null;
  }

  return (
    <div className="absolute bottom-4 left-1/2 flex -translate-x-1/2 flex-col gap-2">
      {mailWaiting && (
        <div className="flex items-center gap-4 rounded-lg bg-background/90 px-4 py-3 text-lg shadow-lg">
          <LuMail className="size-6 text-selected" />
          <span>
            {t("mail.delivered", {
              time: new Date(
                (mail.last_delivery ?? 0) * 1000,
              ).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }),
            })}
          </span>
          <Button
            size="sm"
            variant="select"
            onClick={() => act("household/mail/collected")}
          >
            {t("mail.collected")}
          </Button>
        </div>
      )}
      {binsDue && (
        <div className="flex items-center gap-4 rounded-lg bg-background/90 px-4 py-3 text-lg shadow-lg">
          <LuTrash2 className="size-6 text-selected" />
          <span>{t("bins.due", { bins: bins.tonight.join(", ") })}</span>
          <Button
            size="sm"
            variant="select"
            onClick={() => act("household/bins/out")}
          >
            {t("bins.out")}
          </Button>
        </div>
      )}
    </div>
  );
}

/** Keep the screen on while the wall is open, where the browser allows it. */
function useWakeLock() {
  useEffect(() => {
    if (!("wakeLock" in navigator)) {
      return;
    }

    let lock: WakeLockSentinel | null = null;
    let cancelled = false;

    const request = async () => {
      try {
        lock = await navigator.wakeLock.request("screen");
      } catch {
        // denied, for example on battery saver; the wall still works
      }

      if (cancelled) {
        lock?.release();
      }
    };

    // the browser drops the lock whenever the page is hidden
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        request();
      }
    };

    request();
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVisibility);
      lock?.release();
    };
  }, []);
}

function useAutoHideControls() {
  const [controlsVisible, setControlsVisible] = useState(true);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const showControls = useCallback(() => {
    setControlsVisible(true);
    clearTimeout(timer.current);
    timer.current = setTimeout(
      () => setControlsVisible(false),
      CONTROLS_TIMEOUT_MS,
    );
  }, []);

  useEffect(() => {
    showControls();
    return () => clearTimeout(timer.current);
  }, [showControls]);

  return { controlsVisible, showControls };
}

function useFullscreen() {
  const [isFullscreen, setIsFullscreen] = useState(
    document.fullscreenElement !== null,
  );

  useEffect(() => {
    const onChange = () => setIsFullscreen(document.fullscreenElement !== null);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  const toggleFullscreen = useCallback(() => {
    if (document.fullscreenElement) {
      document.exitFullscreen();
    } else {
      document.documentElement.requestFullscreen().catch(() => {
        // the browser refused, for example without a user gesture
      });
    }
  }, []);

  return { isFullscreen, toggleFullscreen };
}

import { useCallback, useState } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { baseUrl } from "@/api/baseUrl";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

type TapCandidate = {
  text: string;
  confidence: number;
  votes: number;
  known_name?: string | null;
  known_plate?: string | null;
};

type TapResponse = {
  success: boolean;
  object_id: string | null;
  label: string | null;
  plate: string | null;
  known_name: string | null;
  candidates: TapCandidate[];
  closeup_id: string | null;
  zooming: boolean;
};

type TapState =
  | { state: "idle" }
  | { state: "reading"; x: number; y: number }
  | { state: "done"; x: number; y: number; result: TapResponse }
  | { state: "error"; reason?: string };

type PlateTapOverlayProps = {
  camera: string;
  width: number;
  height: number;
  onClose: () => void;
};

/**
 * Tap to read (fork addition): tap a car in the live view to read its plate
 * from the full resolution stream. A camera with plate zoom also zooms in on
 * it, and that close-up is saved with the car.
 */
export default function PlateTapOverlay({
  camera,
  width,
  height,
  onClose,
}: PlateTapOverlayProps) {
  const { t } = useTranslation(["views/live"]);
  const [tap, setTap] = useState<TapState>({ state: "idle" });

  const onTap = useCallback(
    async (event: React.MouseEvent<HTMLDivElement>) => {
      if (tap.state === "reading") {
        return;
      }

      const rect = event.currentTarget.getBoundingClientRect();
      const x = Math.min(
        Math.max((event.clientX - rect.left) / rect.width, 0),
        1,
      );
      const y = Math.min(
        Math.max((event.clientY - rect.top) / rect.height, 0),
        1,
      );
      setTap({ state: "reading", x, y });

      try {
        const response = await axios.post<TapResponse>(
          `plate-zoom/${camera}/tap`,
          null,
          { params: { x: x.toFixed(4), y: y.toFixed(4) } },
        );
        setTap({ state: "done", x, y, result: response.data });
      } catch (error) {
        const reason = axios.isAxiosError(error)
          ? error.response?.data?.reason
          : undefined;
        setTap({ state: "error", reason });
      }
    },
    [camera, tap.state],
  );

  const marker = tap.state === "reading" || tap.state === "done" ? tap : null;

  return (
    <>
      <div
        className="absolute z-40 cursor-crosshair"
        style={{ width, height }}
        onClick={onTap}
      >
        {marker && (
          <div
            className={cn(
              "pointer-events-none absolute size-8 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white",
              tap.state === "reading" && "animate-pulse",
            )}
            style={{ left: marker.x * width, top: marker.y * height }}
          />
        )}
      </div>
      <div className="absolute bottom-2 left-1/2 z-50 flex w-[min(92%,26rem)] -translate-x-1/2 flex-col gap-2 rounded-lg bg-background/90 p-3 text-sm shadow-lg">
        <div className="flex items-center justify-between gap-2">
          <div className="text-primary">
            {tap.state === "idle" && t("plateTap.hint")}
            {tap.state === "reading" && (
              <div className="flex items-center gap-2">
                <ActivityIndicator className="size-4" />
                {t("plateTap.reading")}
              </div>
            )}
            {tap.state === "error" &&
              (tap.reason === "lpr_disabled"
                ? t("plateTap.lprOff")
                : tap.reason === "busy"
                  ? t("plateTap.busy")
                  : t("plateTap.failed"))}
            {tap.state === "done" && !tap.result.plate && t("plateTap.noPlate")}
            {tap.state === "done" && tap.result.plate && (
              <span>
                <span className="font-mono text-lg font-semibold tracking-wider">
                  {tap.result.plate}
                </span>
                {tap.result.known_name && (
                  <span className="ml-2 text-muted-foreground">
                    {t("plateTap.known", { name: tap.result.known_name })}
                  </span>
                )}
              </span>
            )}
          </div>
          <Button size="sm" onClick={onClose}>
            {t("button.close", { ns: "common" })}
          </Button>
        </div>
        {tap.state === "done" && tap.result.closeup_id && (
          <img
            className="max-h-32 w-auto self-start rounded"
            src={`${baseUrl}api/plate-zoom/closeup/${tap.result.closeup_id}?car=true`}
            alt={t("plateTap.alt")}
          />
        )}
        {tap.state === "done" && tap.result.zooming && (
          <div className="text-xs text-muted-foreground">
            {t("plateTap.zooming")}
          </div>
        )}
        {tap.state === "done" && !tap.result.object_id && (
          <div className="text-xs text-muted-foreground">
            {t("plateTap.noCar")}
          </div>
        )}
      </div>
    </>
  );
}

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { useApiHost } from "@/api";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { cn } from "@/lib/utils";

type Box = { x: number; y: number; w: number; h: number };

type EnhancedImage = {
  url: string;
  used: number;
  total: number;
  ai: boolean;
};

type PlateCandidate = {
  text: string;
  confidence: number;
  votes: number;
  known_name?: string | null;
  known_plate?: string | null;
};

type Reading =
  | { state: "loading" }
  | { state: "done"; candidates: PlateCandidate[] }
  | { state: "error"; reason?: string };

type EnhanceDialogProps = {
  camera: string;
  frameTime: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

const SCALES = ["1", "2", "3", "4"];

function clamp(value: number) {
  return Math.min(1, Math.max(0, value));
}

/**
 * Enhance (fork addition): pick an area of a recorded frame and get it back
 * enlarged, denoised, sharpened, and with lifted contrast. Frames around the
 * moment can be combined (following a moving subject), a tilted plate can be
 * straightened, an AI model can do the enlarging, and the plate can be read.
 */
export default function EnhanceDialog({
  camera,
  frameTime,
  open,
  onOpenChange,
}: Readonly<EnhanceDialogProps>) {
  const { t } = useTranslation(["views/videoTools"]);
  const apiHost = useApiHost();
  const imageRef = useRef<HTMLImageElement | null>(null);
  const dragStart = useRef<{ x: number; y: number } | null>(null);
  const [box, setBox] = useState<Box | null>(null);
  const [scale, setScale] = useState("2");
  const [denoise, setDenoise] = useState(true);
  const [contrast, setContrast] = useState(true);
  const [sharpen, setSharpen] = useState(true);
  const [stack, setStack] = useState(true);
  const [straighten, setStraighten] = useState(false);
  const [ai, setAi] = useState(false);
  const [result, setResult] = useState<EnhancedImage>();
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [reading, setReading] = useState<Reading>();

  // a new frame starts fresh
  useEffect(() => {
    if (open) {
      setBox(null);
      setResult(undefined);
      setFailed(false);
      setReading(undefined);
    }
  }, [open, frameTime]);

  // the picture lives in a blob URL, freed when it is replaced
  useEffect(() => {
    return () => {
      if (result) {
        URL.revokeObjectURL(result.url);
      }
    };
  }, [result]);

  const originalUrl = `${apiHost}api/${camera}/recordings/${frameTime}/snapshot.jpg`;

  const relativePoint = useCallback((event: React.PointerEvent) => {
    const rect = imageRef.current?.getBoundingClientRect();

    if (!rect || rect.width === 0 || rect.height === 0) {
      return null;
    }

    return {
      x: clamp((event.clientX - rect.left) / rect.width),
      y: clamp((event.clientY - rect.top) / rect.height),
    };
  }, []);

  const onPointerDown = useCallback(
    (event: React.PointerEvent) => {
      const point = relativePoint(event);

      if (point) {
        (event.target as Element).setPointerCapture?.(event.pointerId);
        dragStart.current = point;
        setBox({ ...point, w: 0, h: 0 });
      }
    },
    [relativePoint],
  );

  const onPointerMove = useCallback(
    (event: React.PointerEvent) => {
      const start = dragStart.current;
      const point = relativePoint(event);

      if (!start || !point) {
        return;
      }

      setBox({
        x: Math.min(start.x, point.x),
        y: Math.min(start.y, point.y),
        w: Math.abs(point.x - start.x),
        h: Math.abs(point.y - start.y),
      });
    },
    [relativePoint],
  );

  const onPointerUp = useCallback(() => {
    dragStart.current = null;

    // a click without a drag means "whole frame"
    setBox((current) =>
      current && (current.w < 0.02 || current.h < 0.02) ? null : current,
    );
  }, []);

  const params = useMemo(() => {
    const values: Record<string, string> = {
      scale,
      denoise: String(denoise),
      contrast: String(contrast),
      sharpen: sharpen ? "1" : "0",
      stack: stack ? "9" : "1",
      straighten: String(straighten),
      ai: String(ai),
    };

    if (box) {
      values.x = box.x.toFixed(4);
      values.y = box.y.toFixed(4);
      values.w = box.w.toFixed(4);
      values.h = box.h.toFixed(4);
    }

    return values;
  }, [ai, box, contrast, denoise, scale, sharpen, stack, straighten]);

  const runEnhance = useCallback(async () => {
    setFailed(false);
    setLoading(true);

    try {
      const response = await axios.get<Blob>(
        `${camera}/recordings/${frameTime}/enhanced.jpg`,
        { params, responseType: "blob" },
      );
      setResult({
        url: URL.createObjectURL(response.data),
        used: Number(response.headers["x-frames-used"] ?? 1),
        total: Number(response.headers["x-frames-total"] ?? 1),
        ai: response.headers["x-enhance-ai"] === "true",
      });
    } catch {
      setResult(undefined);
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [camera, frameTime, params]);

  const runRead = useCallback(async () => {
    setReading({ state: "loading" });

    try {
      const response = await axios.get<{ candidates: PlateCandidate[] }>(
        `${camera}/recordings/${frameTime}/read_text`,
        // reading always combines frames: the vote needs several reads
        { params: { ...params, stack: "9" } },
      );
      setReading({ state: "done", candidates: response.data.candidates });
    } catch (error) {
      const reason = axios.isAxiosError(error)
        ? (error.response?.data as { reason?: string } | undefined)?.reason
        : undefined;
      setReading({ state: "error", reason });
    }
  }, [camera, frameTime, params]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[95dvh] max-w-5xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("enhance.title")}</DialogTitle>
          <DialogDescription>{t("enhance.description")}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-1">
            <div className="text-sm text-muted-foreground">
              {t("enhance.original")}
            </div>
            <div
              className="relative w-full touch-none select-none"
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={onPointerUp}
            >
              <img
                ref={imageRef}
                src={originalUrl}
                alt=""
                draggable={false}
                className="w-full rounded-md"
              />
              {box && box.w > 0 && box.h > 0 && (
                <div
                  className="pointer-events-none absolute border-2 border-selected bg-selected/10"
                  style={{
                    left: `${box.x * 100}%`,
                    top: `${box.y * 100}%`,
                    width: `${box.w * 100}%`,
                    height: `${box.h * 100}%`,
                  }}
                />
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
            <div className="flex items-center gap-2">
              <Label>{t("enhance.scale")}</Label>
              <ToggleGroup
                type="single"
                size="sm"
                value={scale}
                onValueChange={(value) => value && setScale(value)}
              >
                {SCALES.map((value) => (
                  <ToggleGroupItem
                    key={value}
                    value={value}
                    className={cn(scale !== value && "text-muted-foreground")}
                  >
                    {value}x
                  </ToggleGroupItem>
                ))}
              </ToggleGroup>
            </div>
            <div className="flex items-center gap-2">
              <Switch
                id="enhance-denoise"
                checked={denoise}
                onCheckedChange={setDenoise}
              />
              <Label htmlFor="enhance-denoise">{t("enhance.denoise")}</Label>
            </div>
            <div className="flex items-center gap-2">
              <Switch
                id="enhance-sharpen"
                checked={sharpen}
                onCheckedChange={setSharpen}
              />
              <Label htmlFor="enhance-sharpen">{t("enhance.sharpen")}</Label>
            </div>
            <div className="flex items-center gap-2">
              <Switch
                id="enhance-contrast"
                checked={contrast}
                onCheckedChange={setContrast}
              />
              <Label htmlFor="enhance-contrast">{t("enhance.contrast")}</Label>
            </div>
            <div
              className="flex items-center gap-2"
              title={t("enhance.stackHint")}
            >
              <Switch
                id="enhance-stack"
                checked={stack}
                onCheckedChange={setStack}
              />
              <Label htmlFor="enhance-stack">{t("enhance.stack")}</Label>
            </div>
            <div
              className="flex items-center gap-2"
              title={t("enhance.straightenHint")}
            >
              <Switch
                id="enhance-straighten"
                checked={straighten}
                onCheckedChange={setStraighten}
              />
              <Label htmlFor="enhance-straighten">
                {t("enhance.straighten")}
              </Label>
            </div>
            <div
              className="flex items-center gap-2"
              title={t("enhance.aiHint")}
            >
              <Switch id="enhance-ai" checked={ai} onCheckedChange={setAi} />
              <Label htmlFor="enhance-ai">{t("enhance.ai")}</Label>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="select"
              onClick={runEnhance}
              disabled={loading}
              data-testid="enhance-run"
            >
              {t("enhance.run")}
            </Button>
            <Button
              onClick={runRead}
              disabled={reading?.state === "loading"}
              data-testid="enhance-read"
            >
              {t("enhance.read.run")}
            </Button>
            {box && (
              <Button onClick={() => setBox(null)}>
                {t("enhance.clearArea")}
              </Button>
            )}
            {result && !loading && (
              <Button asChild>
                <a
                  href={result.url}
                  download={`${camera}_enhanced${result.ai ? "_ai" : ""}.jpg`}
                >
                  {t("enhance.download")}
                </a>
              </Button>
            )}
          </div>
          {reading && (
            <div
              className="flex flex-col gap-1 rounded-md border p-3 text-sm"
              data-testid="enhance-reading"
            >
              {reading.state === "loading" && (
                <ActivityIndicator className="my-2" />
              )}
              {reading.state === "error" && (
                <div className="text-danger">
                  {reading.reason === "lpr_disabled"
                    ? t("enhance.read.lprOff")
                    : reading.reason === "busy"
                      ? t("enhance.read.busy")
                      : t("enhance.read.failed")}
                </div>
              )}
              {reading.state === "done" && reading.candidates.length === 0 && (
                <div className="text-muted-foreground">
                  {t("enhance.read.noText")}
                </div>
              )}
              {reading.state === "done" && reading.candidates.length > 0 && (
                <>
                  <div className="text-muted-foreground">
                    {t("enhance.read.title")}
                  </div>
                  {reading.candidates.map((candidate, index) => (
                    <div
                      key={candidate.text}
                      className="flex items-baseline gap-3"
                    >
                      <span
                        className={cn(
                          "font-mono tracking-wider",
                          index === 0 ? "text-lg font-semibold" : "text-base",
                        )}
                      >
                        {candidate.text}
                      </span>
                      <span className="text-muted-foreground">
                        {t("enhance.read.confidence", {
                          percent: Math.round(candidate.confidence * 100),
                        })}
                      </span>
                      {candidate.known_name && (
                        <span className="text-primary">
                          {t("enhance.read.known", {
                            name: candidate.known_name,
                            plate: candidate.known_plate,
                          })}
                        </span>
                      )}
                    </div>
                  ))}
                </>
              )}
            </div>
          )}
          {(result || loading || failed) && (
            <div className="flex flex-col gap-1">
              <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
                <span>{t("enhance.enhanced")}</span>
                {result && !loading && result.total > 1 && (
                  <span data-testid="enhance-frames">
                    {t("enhance.combined", {
                      used: result.used,
                      total: result.total,
                    })}
                  </span>
                )}
              </div>
              {result && !loading && result.ai && (
                <div
                  className="rounded-md bg-amber-500/15 px-2 py-1 text-sm text-amber-700 dark:text-amber-400"
                  data-testid="enhance-ai-notice"
                >
                  {t("enhance.aiResult")}
                </div>
              )}
              {loading && <ActivityIndicator className="my-6" />}
              {failed && !loading && (
                <div className="text-sm text-danger">{t("enhance.failed")}</div>
              )}
              {result && !loading && (
                <img src={result.url} alt="" className="w-full rounded-md" />
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

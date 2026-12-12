import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
 * enlarged, denoised, sharpened, and with lifted contrast.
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
  const [stack, setStack] = useState(false);
  const [resultUrl, setResultUrl] = useState<string>();
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  // a new frame starts fresh
  useEffect(() => {
    if (open) {
      setBox(null);
      setResultUrl(undefined);
      setFailed(false);
    }
  }, [open, frameTime]);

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

  const enhancedUrl = useMemo(() => {
    const params = new URLSearchParams({
      scale,
      denoise: String(denoise),
      contrast: String(contrast),
      sharpen: sharpen ? "1" : "0",
      stack: stack ? "5" : "1",
    });

    if (box) {
      params.set("x", box.x.toFixed(4));
      params.set("y", box.y.toFixed(4));
      params.set("w", box.w.toFixed(4));
      params.set("h", box.h.toFixed(4));
    }

    return `${apiHost}api/${camera}/recordings/${frameTime}/enhanced.jpg?${params.toString()}`;
  }, [
    apiHost,
    box,
    camera,
    contrast,
    denoise,
    frameTime,
    scale,
    sharpen,
    stack,
  ]);

  const runEnhance = useCallback(() => {
    setFailed(false);
    setLoading(true);
    setResultUrl(enhancedUrl);
  }, [enhancedUrl]);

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
            {box && (
              <Button onClick={() => setBox(null)}>
                {t("enhance.clearArea")}
              </Button>
            )}
            {resultUrl && !loading && !failed && (
              <Button asChild>
                <a href={resultUrl} download={`${camera}_enhanced.jpg`}>
                  {t("enhance.download")}
                </a>
              </Button>
            )}
          </div>
          {resultUrl && (
            <div className="flex flex-col gap-1">
              <div className="text-sm text-muted-foreground">
                {t("enhance.enhanced")}
              </div>
              {loading && <ActivityIndicator className="my-6" />}
              {failed && (
                <div className="text-sm text-danger">{t("enhance.failed")}</div>
              )}
              <img
                key={resultUrl}
                src={resultUrl}
                alt=""
                className={cn(
                  "w-full rounded-md",
                  (loading || failed) && "hidden",
                )}
                onLoad={() => setLoading(false)}
                onError={() => {
                  setLoading(false);
                  setFailed(true);
                }}
              />
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

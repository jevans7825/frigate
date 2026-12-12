import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { IoClose } from "react-icons/io5";
import { useApiHost } from "@/api";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { MapLayout } from "@/types/propertyMap";

// how often the still picture refreshes, in milliseconds
const REFRESH_MS = 1000;

type CameraPreviewProps = {
  camera: string;
  layout: MapLayout;
  cameraName: (camera: string) => string;
  // a tapped camera gets a panel beside the map, with a close button; a
  // hovered one floats next to the camera on the map
  pinned: boolean;
  onOpen: () => void;
  onClose: () => void;
  onPointerEnter?: () => void;
  onPointerLeave?: () => void;
};

/**
 * A small live picture from a camera, shown next to it on the property map
 * (fork addition). It refreshes the camera's latest frame every second,
 * which is light enough to leave open, rather than starting a stream.
 */
export default function CameraPreview({
  camera,
  layout,
  cameraName,
  pinned,
  onOpen,
  onClose,
  onPointerEnter,
  onPointerLeave,
}: CameraPreviewProps) {
  const { t } = useTranslation(["views/propertyMap"]);
  const apiHost = useApiHost();
  const [tick, setTick] = useState(() => Date.now());
  // hide the broken picture icon while a camera has no frame to show
  const [broken, setBroken] = useState(false);
  const placement = layout.cameras[camera];

  useEffect(() => {
    const timer = setInterval(() => setTick(Date.now()), REFRESH_MS);
    return () => clearInterval(timer);
  }, [camera]);

  useEffect(() => setBroken(false), [camera]);

  if (!placement) {
    return null;
  }

  const left = (placement.x / layout.width) * 100;
  const top = (placement.y / layout.height) * 100;
  // open toward the middle of the map so the card stays on it
  const below = top < 50;
  const shiftX = left < 25 ? "0%" : left > 75 ? "-100%" : "-50%";

  return (
    <div
      data-testid={`map-preview-${camera}`}
      className={cn(
        "overflow-hidden rounded-lg border bg-card",
        !pinned &&
          "pointer-events-auto absolute z-10 w-56 max-w-[60%] shadow-lg",
      )}
      style={
        pinned
          ? undefined
          : {
              left: `${left}%`,
              top: `${top}%`,
              transform: `translate(${shiftX}, ${below ? "12px" : "calc(-100% - 12px)"})`,
            }
      }
      onPointerEnter={onPointerEnter}
      onPointerLeave={onPointerLeave}
    >
      <div className="flex items-center justify-between gap-1 px-2 py-1">
        <span className="truncate text-sm font-medium">
          {cameraName(camera)}
        </span>
        {pinned && (
          <button
            type="button"
            className="rounded p-0.5 text-muted-foreground hover:text-primary"
            aria-label={t("preview.close")}
            onClick={onClose}
          >
            <IoClose className="size-4" />
          </button>
        )}
      </div>
      <button
        type="button"
        className="block w-full"
        aria-label={t("preview.open", { camera: cameraName(camera) })}
        onClick={onOpen}
      >
        <img
          src={`${apiHost}api/${camera}/latest.webp?height=240&cache=${tick}`}
          alt=""
          className={cn(
            "aspect-video w-full bg-black object-contain",
            broken && "invisible",
          )}
          onLoad={() => setBroken(false)}
          onError={() => setBroken(true)}
        />
      </button>
      <div className="p-1.5">
        <Button size="sm" className="w-full" onClick={onOpen}>
          {t("preview.openLive")}
        </Button>
      </div>
    </div>
  );
}

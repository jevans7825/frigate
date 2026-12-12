import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { LuPlay } from "react-icons/lu";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";
import { LocatedSound, PropertyMapResponse } from "@/types/propertyMap";
import { getTranslatedLabel } from "@/utils/i18n";
import {
  useCameraFriendlyName,
  useOpenInHistory,
} from "@/components/insights/names";
import { useToolTime } from "@/components/video-tools/useToolTime";
import MapCanvas from "./MapCanvas";
import SoundMarker from "./SoundMarker";
import { periodAfter } from "./usePropertyMap";

type SoundsTabProps = {
  map: PropertyMapResponse;
  imageVersion: number;
};

/** Sounds the cameras heard, placed where they most likely came from. */
export default function SoundsTab({ map, imageVersion }: SoundsTabProps) {
  const { t } = useTranslation(["views/propertyMap"]);
  const formatTime = useToolTime();
  const cameraName = useCameraFriendlyName();
  const openInHistory = useOpenInHistory();
  const [period, setPeriod] = useState("day");
  const [label, setLabel] = useState("all");
  const after = useMemo(() => Math.floor(periodAfter(period)), [period]);
  const { data } = useSWR<{ sounds: LocatedSound[] }>(
    `property-map/sounds?after=${after}`,
    { refreshInterval: 5000 },
  );
  const [selectedId, setSelectedId] = useState<string>();
  const all = useMemo(() => data?.sounds ?? [], [data]);
  const labels = useMemo(
    () => [...new Set(all.map((sound) => sound.label))].sort(),
    [all],
  );
  const sounds = all.filter(
    (sound) => label === "all" || sound.label === label,
  );
  const layout = map.layout;
  const unit = Math.max(layout.width, layout.height) / 100;
  const audioCameras = Object.entries(map.cameras)
    .filter(([, camera]) => camera.audio)
    .map(([name]) => name);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm text-muted-foreground">
          {!map.sound_locator.enabled
            ? t("sounds.disabled")
            : audioCameras.length === 0
              ? t("sounds.noAudio")
              : audioCameras.filter((name) => layout.cameras[name]).length < 2
                ? t("sounds.oneCamera")
                : t("sounds.summary", { count: sounds.length })}
        </div>
        <div className="flex gap-2">
          <Select value={label} onValueChange={setLabel}>
            <SelectTrigger className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">{t("sounds.allSounds")}</SelectItem>
              {labels.map((name) => (
                <SelectItem key={name} value={name}>
                  {getTranslatedLabel(name, "audio")}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={period} onValueChange={setPeriod}>
            <SelectTrigger className="w-40">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="day">{t("period.day")}</SelectItem>
              <SelectItem value="week">{t("period.week")}</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>
      <div className="flex flex-col gap-3 lg:flex-row">
        <div className="min-w-0 flex-1">
          <MapCanvas
            layout={layout}
            hasImage={map.has_image}
            imageVersion={imageVersion}
            cameraName={cameraName}
          >
            {sounds.map((sound) => (
              <SoundMarker
                key={sound.id}
                sound={sound}
                unit={unit}
                active={sound.ongoing}
                selected={sound.id === selectedId}
                onClick={() => setSelectedId(sound.id)}
              />
            ))}
          </MapCanvas>
        </div>
        <div className="flex max-h-[70vh] w-full flex-col gap-2 overflow-y-auto lg:w-80">
          {sounds.length === 0 ? (
            <div className="p-4 text-center text-sm text-muted-foreground">
              {t("sounds.none")}
            </div>
          ) : (
            sounds.map((sound) => (
              <div
                key={`row-${sound.id}`}
                data-testid={`sound-row-${sound.id}`}
                className={cn(
                  "flex flex-col gap-1 rounded-lg border p-2 text-sm",
                  sound.id === selectedId
                    ? "border-selected bg-secondary"
                    : "bg-card",
                )}
              >
                <button
                  type="button"
                  className="flex flex-col gap-1 text-left"
                  aria-pressed={sound.id === selectedId}
                  onClick={() => setSelectedId(sound.id)}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <span className="font-medium">
                      {getTranslatedLabel(sound.label, "audio")}
                    </span>
                    {sound.ongoing ? (
                      <Badge>{t("sounds.now")}</Badge>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        {formatTime(sound.start_time)}
                      </span>
                    )}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {t("sounds.loudestAt", {
                      camera: cameraName(sound.loudest_camera),
                    })}
                    {" · "}
                    {t("sounds.heardBy", {
                      count: Object.keys(sound.levels).length,
                    })}
                  </div>
                </button>
                {sound.id === selectedId && (
                  <div className="flex flex-col gap-1">
                    {Object.entries(sound.levels)
                      .sort(([, a], [, b]) => b - a)
                      .map(([camera, level]) => (
                        <div
                          key={camera}
                          className="flex items-center gap-2 text-xs"
                        >
                          <span className="w-24 truncate">
                            {cameraName(camera)}
                          </span>
                          <div className="h-2 flex-1 rounded bg-secondary">
                            <div
                              className="h-2 rounded bg-orange-500"
                              style={{
                                width: `${Math.max(4, Math.min(100, ((level + 80) / 80) * 100))}%`,
                              }}
                            />
                          </div>
                          <span className="w-14 text-right text-muted-foreground">
                            {t("sounds.level", { value: Math.round(level) })}
                          </span>
                        </div>
                      ))}
                    <Button
                      size="sm"
                      className="mt-1 flex items-center gap-1 self-start"
                      onClick={() => {
                        openInHistory(
                          sound.loudest_camera,
                          sound.start_time - 3,
                        );
                      }}
                    >
                      <LuPlay className="size-4" />
                      {t("sounds.listen")}
                    </Button>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </div>
      <div className="text-xs text-muted-foreground">{t("sounds.hint")}</div>
    </div>
  );
}

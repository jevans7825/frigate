import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import useSWR from "swr";
import { TbFocusCentered } from "react-icons/tb";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import {
  LiveMap,
  LiveMapObject,
  PropertyMapResponse,
} from "@/types/propertyMap";
import { useCameraFriendlyName } from "@/components/insights/names";
import CameraPreview from "./CameraPreview";
import MapCanvas from "./MapCanvas";
import SoundMarker from "./SoundMarker";
import { requestFollow } from "./followHandoff";
import { labelColor } from "./mapMath";
import { getTranslatedLabel } from "@/utils/i18n";

type LiveMapTabProps = {
  map: PropertyMapResponse;
  imageVersion: number;
};

/** Everything the cameras see right now, placed on the map. */
export default function LiveMapTab({ map, imageVersion }: LiveMapTabProps) {
  const { t } = useTranslation(["views/propertyMap"]);
  const navigate = useNavigate();
  const cameraName = useCameraFriendlyName();
  const [showCones, setShowCones] = useState(true);
  const { data: live } = useSWR<LiveMap>("property-map/live", {
    refreshInterval: 1000,
    revalidateOnFocus: false,
  });
  const layout = map.layout;
  const unit = Math.max(layout.width, layout.height) / 100;
  const placed = Object.keys(layout.cameras);

  // a tapped camera stays open; a hovered one closes when the mouse leaves
  // both the camera and its preview, after a moment to move between them
  const [pinned, setPinned] = useState<string>();
  const [hovered, setHovered] = useState<string>();
  const hideTimer = useRef<ReturnType<typeof setTimeout> | undefined>(
    undefined,
  );
  const keepHover = useCallback(() => clearTimeout(hideTimer.current), []);
  const onCameraHover = useCallback((camera: string | null) => {
    clearTimeout(hideTimer.current);

    if (camera) {
      setHovered(camera);
    } else {
      hideTimer.current = setTimeout(() => setHovered(undefined), 300);
    }
  }, []);
  const leavePreview = useCallback(() => onCameraHover(null), [onCameraHover]);
  useEffect(() => () => clearTimeout(hideTimer.current), []);

  const follow = (obj: LiveMapObject) => {
    requestFollow(obj.camera, obj.id);
    navigate(`/#${obj.camera}`);
  };

  // one row per object, with the cameras it was followed through
  const objects = useMemo(
    () =>
      [...(live?.objects ?? [])].sort(
        (a, b) =>
          a.label.localeCompare(b.label) || a.camera.localeCompare(b.camera),
      ),
    [live],
  );

  return (
    <div className="flex flex-col gap-3 lg:flex-row">
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex items-center gap-2">
          <Switch
            id="map-cones"
            checked={showCones}
            onCheckedChange={setShowCones}
          />
          <Label htmlFor="map-cones">{t("live.showViews")}</Label>
        </div>
        <MapCanvas
          layout={layout}
          hasImage={map.has_image}
          imageVersion={imageVersion}
          cones={showCones ? placed : []}
          coneOpacity={0.1}
          cameraName={cameraName}
          onCameraClick={(camera) =>
            setPinned((current) => (current === camera ? undefined : camera))
          }
          onCameraHover={onCameraHover}
          overlay={
            hovered &&
            hovered !== pinned && (
              <CameraPreview
                camera={hovered}
                layout={layout}
                cameraName={cameraName}
                pinned={false}
                onOpen={() => navigate(`/#${hovered}`)}
                onClose={() => setHovered(undefined)}
                onPointerEnter={keepHover}
                onPointerLeave={leavePreview}
              />
            )
          }
        >
          {Object.entries(live?.levels ?? {}).map(([camera, level]) => {
            const placement = layout.cameras[camera];

            if (!placement || level < -70) {
              return null;
            }

            // a ring that grows with how loud it is at the camera
            return (
              <circle
                key={`level-${camera}`}
                cx={placement.x}
                cy={placement.y}
                r={unit * (2 + ((level + 70) / 70) * 6)}
                fill="none"
                stroke="#f97316"
                strokeOpacity={0.6}
                strokeWidth={unit * 0.3}
              />
            );
          })}
          {(live?.sounds ?? []).map((sound) => (
            <SoundMarker key={sound.id} sound={sound} unit={unit} active />
          ))}
          {objects.map((obj) => (
            <g
              key={`${obj.camera}-${obj.id}`}
              data-testid={`map-object-${obj.id}`}
              className="cursor-pointer"
              onClick={() => follow(obj)}
            >
              <title>
                {`${obj.sub_label ?? getTranslatedLabel(obj.label)} · ${cameraName(obj.camera)}`}
              </title>
              <circle
                cx={obj.x}
                cy={obj.y}
                r={unit * 1.3}
                fill={labelColor(obj.label)}
                fillOpacity={obj.stationary ? 0.5 : 1}
                stroke="white"
                strokeWidth={unit * 0.3}
              />
              {obj.sub_label && (
                <text
                  x={obj.x}
                  y={obj.y + unit * 3.4}
                  textAnchor="middle"
                  fontSize={unit * 1.8}
                  className="fill-white"
                  stroke="black"
                  strokeOpacity={0.7}
                  strokeWidth={unit * 0.3}
                  paintOrder="stroke"
                >
                  {obj.sub_label}
                </text>
              )}
            </g>
          ))}
        </MapCanvas>
        <div className="text-xs text-muted-foreground">{t("live.hint")}</div>
      </div>
      <div className="flex w-full flex-col gap-2 lg:w-72">
        {pinned && (
          <CameraPreview
            camera={pinned}
            layout={layout}
            cameraName={cameraName}
            pinned
            onOpen={() => navigate(`/#${pinned}`)}
            onClose={() => setPinned(undefined)}
          />
        )}
        <div className="font-medium">{t("live.nowSeen")}</div>
        {objects.length === 0 ? (
          <div className="text-sm text-muted-foreground">
            {t("live.nobody")}
          </div>
        ) : (
          objects.map((obj) => (
            <div
              key={`row-${obj.camera}-${obj.id}`}
              data-testid={`map-row-${obj.id}`}
              className="flex items-center justify-between gap-2 rounded-lg border bg-card p-2"
            >
              <div className="flex items-center gap-2">
                <span
                  className="size-3 rounded-full"
                  style={{ backgroundColor: labelColor(obj.label) }}
                />
                <div className="flex flex-col">
                  <span className="text-sm font-medium">
                    {obj.sub_label ?? getTranslatedLabel(obj.label)}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {cameraName(obj.camera)}
                    {obj.stationary && ` · ${t("live.still")}`}
                  </span>
                </div>
              </div>
              <Button
                size="sm"
                className="flex items-center gap-1"
                aria-label={t("live.follow")}
                onClick={() => follow(obj)}
              >
                <TbFocusCentered className="size-4" />
                {t("live.follow")}
              </Button>
            </div>
          ))
        )}
        {(live?.sounds ?? []).length > 0 && (
          <>
            <div className="mt-2 font-medium">{t("live.hearing")}</div>
            {live?.sounds.map((sound) => (
              <div
                key={`sound-row-${sound.id}`}
                className="rounded-lg border bg-card p-2 text-sm"
              >
                <span className="font-medium">
                  {getTranslatedLabel(sound.label, "audio")}
                </span>
                <span className="text-muted-foreground">
                  {" · "}
                  {t("sounds.loudestAt", {
                    camera: cameraName(sound.loudest_camera),
                  })}
                </span>
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );
}

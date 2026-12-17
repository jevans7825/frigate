import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { baseUrl } from "@/api/baseUrl";
import { PlateZoomCloseup } from "@/types/plateZoom";

type PlateZoomSectionProps = {
  eventId: string;
};

/**
 * Plate zoom (fork addition): the PTZ close-up taken of this car when it
 * stopped, or the area read from the recording after it left, with the plate
 * read from it. Renders nothing if there is none.
 */
export default function PlateZoomSection({ eventId }: PlateZoomSectionProps) {
  const { t } = useTranslation(["views/explore"]);
  const { data } = useSWR<PlateZoomCloseup[]>(
    `plate-zoom?event_id=${encodeURIComponent(eventId)}&limit=1`,
    { revalidateOnFocus: false },
  );
  const closeup = data?.[0];

  if (!closeup || !closeup.has_image) {
    return null;
  }

  const statusText = (status: PlateZoomCloseup["status"]) => {
    switch (status) {
      case "no_plate":
        return t("details.plateZoom.status.no_plate");
      case "not_read":
        return t("details.plateZoom.status.not_read");
      case "failed":
        return t("details.plateZoom.status.failed");
      default:
        return t("details.plateZoom.status.read");
    }
  };

  const imageUrl = `${baseUrl}api/plate-zoom/closeup/${closeup.id}`;

  return (
    <div className="flex flex-col gap-1.5">
      <div className="text-sm text-primary/40">
        {t("details.plateZoom.label")}
      </div>
      <a href={imageUrl} target="_blank" rel="noopener noreferrer">
        <img
          className="max-h-48 w-auto rounded-lg"
          src={`${imageUrl}?car=true`}
          alt={t("details.plateZoom.alt")}
          loading="lazy"
        />
      </a>
      <div className="text-sm">
        {closeup.plate
          ? t("details.plateZoom.read", {
              plate: closeup.plate,
              confidence: Math.round(closeup.confidence * 100),
            })
          : statusText(closeup.status)}
      </div>
      <div className="text-xs text-primary/40">
        {closeup.zoom === 0
          ? t("details.plateZoom.fromRecording")
          : t("details.plateZoom.zoom", {
              zoom: closeup.zoom.toFixed(1),
              width: closeup.plate_width,
            })}
      </div>
    </div>
  );
}

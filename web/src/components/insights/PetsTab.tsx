import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { useApiHost } from "@/api";
import { Badge } from "@/components/ui/badge";
import { PetFinder } from "@/types/smartDetection";
import { useToolTime } from "@/components/video-tools/useToolTime";
import { useCameraFriendlyName, useOpenInHistory } from "./names";
import { Empty } from "./OccupancyTab";

/** The translation key and count for how long ago something was. */
function agoKey(seconds: number): [string, number] {
  if (seconds < 90) {
    return ["pets.justNow", 0];
  }

  const minutes = Math.round(seconds / 60);

  if (minutes < 90) {
    return ["pets.minutesAgo", minutes];
  }

  const hours = Math.round(minutes / 60);
  return hours < 48
    ? ["pets.hoursAgo", hours]
    : ["pets.daysAgo", Math.round(hours / 24)];
}

export default function PetsTab() {
  const { t } = useTranslation(["views/insights"]);
  const apiHost = useApiHost();
  const formatTime = useToolTime();
  const cameraName = useCameraFriendlyName();
  const openInHistory = useOpenInHistory();
  const { data } = useSWR<PetFinder>("smart/pets", { refreshInterval: 5000 });
  const now = Date.now() / 1000;

  if (data && data.pets.length === 0) {
    return <Empty text={t("pets.none")} />;
  }

  return (
    <div className="flex flex-col gap-3">
      {data && !data.configured && (
        <div className="text-sm text-muted-foreground">{t("pets.hint")}</div>
      )}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {(data?.pets ?? []).map((pet) => (
          <div
            key={pet.name}
            className="flex flex-col overflow-hidden rounded-lg border bg-card"
          >
            {pet.last_seen ? (
              <img
                className="aspect-video w-full object-cover"
                src={`${apiHost}api/events/${pet.last_seen.event_id}/snapshot.jpg?crop=1&height=360`}
                alt={pet.name}
                loading="lazy"
              />
            ) : (
              <div className="aspect-video w-full bg-secondary" />
            )}
            <div className="flex flex-col gap-2 p-3">
              <div className="flex items-center gap-2">
                <span className="text-lg font-medium">{pet.name}</span>
                {pet.visible_now.length > 0 && (
                  <Badge variant="secondary">{t("pets.visibleNow")}</Badge>
                )}
              </div>
              <div className="text-sm">
                {pet.visible_now.length > 0
                  ? t("pets.onCamera", {
                      cameras: pet.visible_now
                        .map((seen) => cameraName(seen.camera))
                        .join(", "),
                    })
                  : pet.last_seen
                    ? t("pets.lastSeen", {
                        camera: cameraName(pet.last_seen.camera),
                        ago: t(agoKey(now - pet.last_seen.time)[0], {
                          count: agoKey(now - pet.last_seen.time)[1],
                        }),
                      })
                    : t("pets.neverSeen")}
              </div>
              {Object.keys(pet.today_by_camera).length > 0 && (
                <div className="text-xs text-muted-foreground">
                  {t("pets.today", {
                    cameras: Object.entries(pet.today_by_camera)
                      .sort((a, b) => b[1] - a[1])
                      .map(
                        ([camera, count]) => `${cameraName(camera)} (${count})`,
                      )
                      .join(", "),
                  })}
                </div>
              )}
              {pet.recent.length > 0 && (
                <div className="flex flex-col gap-1">
                  <div className="text-xs font-medium text-muted-foreground">
                    {t("pets.trail")}
                  </div>
                  {pet.recent.slice(0, 6).map((sighting) => (
                    <button
                      key={sighting.event_id}
                      className="flex justify-between rounded px-1 text-left text-sm hover:bg-secondary"
                      onClick={() =>
                        openInHistory(sighting.camera, sighting.start_time - 5)
                      }
                    >
                      <span>
                        {cameraName(sighting.camera)}
                        {sighting.zones.length > 0 &&
                          ` · ${sighting.zones.join(", ").replaceAll("_", " ")}`}
                      </span>
                      <span className="text-muted-foreground">
                        {formatTime(sighting.start_time)}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

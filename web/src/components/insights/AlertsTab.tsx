import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { baseUrl } from "@/api/baseUrl";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { SmartAlert } from "@/types/smartDetection";
import { FrigateConfig } from "@/types/frigateConfig";
import { useToolTime } from "@/components/video-tools/useToolTime";
import { useCameraFriendlyName, useOpenInHistory } from "./names";
import { Empty } from "./OccupancyTab";

type AlertsTabProps = {
  camera?: string;
};

export default function AlertsTab({ camera }: AlertsTabProps) {
  const { t } = useTranslation(["views/insights"]);
  const formatTime = useToolTime();
  const cameraName = useCameraFriendlyName();
  const openInHistory = useOpenInHistory();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const { data: alerts, mutate } = useSWR<SmartAlert[]>(
    camera ? `smart/alerts?camera=${camera}` : "smart/alerts",
    { refreshInterval: 15000 },
  );
  const enabled = config?.smart_detection?.left_behind?.enabled;

  const acknowledge = useCallback(
    async (alert: SmartAlert) => {
      try {
        await axios.post(`smart/alerts/${alert.id}/acknowledge`);
        mutate();
      } catch {
        toast.error(t("alerts.ackFailed"), { position: "top-center" });
      }
    },
    [mutate, t],
  );

  if (alerts && alerts.length === 0) {
    return <Empty text={enabled ? t("alerts.none") : t("alerts.disabled")} />;
  }

  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
      {(alerts ?? []).map((alert) => (
        <div
          key={alert.id}
          className="flex flex-col overflow-hidden rounded-lg border bg-card"
        >
          {alert.snapshot ? (
            <img
              className="aspect-video w-full object-cover"
              src={`${baseUrl}${alert.snapshot}`}
              alt={t(`alerts.kind.${alert.kind}`)}
              loading="lazy"
            />
          ) : (
            <div className="aspect-video w-full bg-secondary" />
          )}
          <div className="flex flex-col gap-1 p-3">
            <div className="flex items-center gap-2">
              <Badge
                variant={
                  alert.kind === "taken_away" ? "destructive" : "default"
                }
              >
                {t(`alerts.kind.${alert.kind}`)}
              </Badge>
              <span className="font-medium">{alert.label}</span>
            </div>
            <div className="text-sm text-muted-foreground">
              {cameraName(alert.camera)}
              {alert.zones.length > 0 &&
                ` · ${alert.zones.join(", ").replaceAll("_", " ")}`}
            </div>
            <div className="text-sm">{formatTime(alert.time)}</div>
            <div className="mt-1 flex gap-2">
              <Button
                size="sm"
                variant="outline"
                onClick={() =>
                  openInHistory(
                    alert.camera,
                    alert.time -
                      (alert.kind === "taken_away"
                        ? (config?.smart_detection?.left_behind
                            ?.taken_confirm ?? 20) + 30
                        : (config?.smart_detection?.left_behind?.left_after ??
                            300) + 30),
                  )
                }
              >
                {t("alerts.viewFootage")}
              </Button>
              {!alert.acknowledged && (
                <Button size="sm" onClick={() => acknowledge(alert)}>
                  {t("alerts.acknowledge")}
                </Button>
              )}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

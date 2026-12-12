import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import { Badge } from "@/components/ui/badge";
import { Progress } from "@/components/ui/progress";
import { DetectionModels } from "@/types/smartDetection";
import { FrigateStats } from "@/types/stats";
import { useCameraFriendlyName } from "./names";

type DeviceLoad = {
  device: string;
  shared: boolean;
  scenes: string[];
  inferenceMs: number;
  framesPerSecond: number;
  // fraction of each second the device spends on inference
  busy: number;
};

/** How busy each device is, from its inference speed and its cameras' detection rate. */
function deviceLoads(
  models: DetectionModels | undefined,
  stats: FrigateStats | undefined,
): DeviceLoad[] {
  const loads = new Map<string, DeviceLoad>();

  for (const model of models?.models ?? []) {
    const fps = model.cameras.reduce(
      (sum, camera) => sum + (stats?.cameras?.[camera]?.detection_fps ?? 0),
      0,
    );
    // a model's frames are split across its devices
    const perDevice = fps / Math.max(1, model.devices.length);

    for (const { device, shared } of model.devices) {
      const runners = Object.entries(stats?.detectors ?? {}).filter(
        ([name]) => name === device || name.startsWith(`${device}#`),
      );
      const inferenceMs = runners.length
        ? runners.reduce((sum, [, det]) => sum + det.inference_speed, 0) /
          runners.length
        : 0;
      const load = loads.get(device) ?? {
        device,
        shared,
        scenes: [],
        inferenceMs,
        framesPerSecond: 0,
        busy: 0,
      };
      load.scenes.push(model.scene);
      load.framesPerSecond += perDevice;
      load.busy =
        (load.framesPerSecond * inferenceMs) /
        1000 /
        Math.max(1, runners.length);
      loads.set(device, load);
    }
  }

  return [...loads.values()];
}

export default function ModelsTab() {
  const { t } = useTranslation(["views/insights"]);
  const cameraName = useCameraFriendlyName();
  const { data: models } = useSWR<DetectionModels>("smart/models");
  const { data: stats } = useSWR<FrigateStats>("stats", {
    refreshInterval: 10000,
  });
  const loads = useMemo(() => deviceLoads(models, stats), [models, stats]);

  return (
    <div className="flex flex-col gap-4">
      <div className="text-sm text-muted-foreground">{t("models.intro")}</div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {loads.map((load) => (
          <div
            key={load.device}
            className="flex flex-col gap-2 rounded-lg border bg-card p-3"
          >
            <div className="flex items-center gap-2">
              <span className="font-medium">{load.device}</span>
              {load.shared && (
                <Badge variant="secondary">{t("models.shared")}</Badge>
              )}
            </div>
            <div className="text-sm text-muted-foreground">
              {t("models.runs", { scenes: load.scenes.join(", ") })}
            </div>
            <Progress value={Math.min(100, load.busy * 100)} />
            <div className="text-sm">
              {t("models.load", {
                busy: Math.round(load.busy * 100),
                fps: load.framesPerSecond.toFixed(1),
                ms: load.inferenceMs.toFixed(1),
              })}
            </div>
            <div className="text-xs text-muted-foreground">
              {load.busy < 0.5
                ? t("models.roomForMore")
                : load.busy < 0.85
                  ? t("models.gettingBusy")
                  : t("models.full")}
            </div>
          </div>
        ))}
      </div>
      <div className="flex flex-col gap-2">
        {(models?.models ?? []).map((model) => (
          <div
            key={model.scene}
            className="flex flex-col gap-1 rounded-lg border bg-card p-3"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{model.scene}</span>
              <span className="text-sm text-muted-foreground">
                {model.path ?? ""} · {model.width}×{model.height} ·{" "}
                {model.model_type}
              </span>
            </div>
            <div className="text-sm">
              {t("models.devices", {
                devices: model.devices.map((d) => d.device).join(", "),
              })}
            </div>
            <div className="text-sm">
              {model.cameras.length > 0
                ? t("models.cameras", {
                    cameras: model.cameras.map(cameraName).join(", "),
                  })
                : t("models.noCameras")}
            </div>
            <div className="text-xs text-muted-foreground">
              {t("models.labels", { count: model.labels.length })}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import Chart from "react-apexcharts";
import { useTheme } from "@/context/theme-provider";
import { cn } from "@/lib/utils";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { LiveOccupancy, OccupancyHistory } from "@/types/smartDetection";
import { useToolTime } from "@/components/video-tools/useToolTime";
import { useCameraFriendlyName } from "./names";

const RANGES = [6, 24, 72, 168];

type ZoneKey = { camera: string; zone: string };

export default function OccupancyTab() {
  const { t } = useTranslation(["views/insights"]);
  const { data: live } = useSWR<LiveOccupancy>("smart/occupancy", {
    refreshInterval: 2000,
  });
  const cameraName = useCameraFriendlyName();
  const [selected, setSelected] = useState<ZoneKey>();
  const [hours, setHours] = useState(24);
  const [label, setLabel] = useState<string>("all");

  const zones = useMemo(
    () =>
      Object.entries(live?.cameras ?? {}).flatMap(([camera, cameraZones]) =>
        Object.entries(cameraZones).map(([zone, counts]) => ({
          camera,
          zone,
          counts,
          total: Object.values(counts).reduce((sum, count) => sum + count, 0),
        })),
      ),
    [live],
  );

  const current =
    selected ??
    (zones.length > 0
      ? { camera: zones[0].camera, zone: zones[0].zone }
      : undefined);

  if (live && !live.enabled) {
    return <Empty text={t("occupancy.disabled")} />;
  }

  if (live && zones.length === 0) {
    return <Empty text={t("occupancy.noZones")} />;
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-6">
        {zones.map((zone) => {
          const active =
            current?.camera === zone.camera && current?.zone === zone.zone;

          return (
            <button
              key={`${zone.camera}-${zone.zone}`}
              className={cn(
                "flex flex-col items-start gap-1 rounded-lg border p-3 text-left",
                active ? "border-selected bg-secondary" : "bg-card",
              )}
              onClick={() =>
                setSelected({ camera: zone.camera, zone: zone.zone })
              }
            >
              <div className="text-xs text-muted-foreground">
                {cameraName(zone.camera)}
              </div>
              <div className="font-medium">
                {zone.zone.replaceAll("_", " ")}
              </div>
              <div className="text-2xl font-semibold">{zone.total}</div>
              <div className="flex flex-wrap gap-1 text-xs text-muted-foreground">
                {Object.entries(zone.counts).map(([name, count]) => (
                  <span key={name}>
                    {t("occupancy.labelCount", { label: name, number: count })}
                  </span>
                ))}
              </div>
            </button>
          );
        })}
      </div>
      {current && (
        <div className="flex flex-col gap-2 rounded-lg border bg-card p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="font-medium">
              {t("occupancy.historyTitle", {
                zone: current.zone.replaceAll("_", " "),
                camera: cameraName(current.camera),
              })}
            </div>
            <div className="flex gap-2">
              <Select value={label} onValueChange={setLabel}>
                <SelectTrigger className="w-32">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">
                    {t("occupancy.allLabels")}
                  </SelectItem>
                  {(live?.labels ?? []).map((name) => (
                    <SelectItem key={name} value={name}>
                      {name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Select
                value={String(hours)}
                onValueChange={(value) => setHours(Number(value))}
              >
                <SelectTrigger className="w-40">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {RANGES.map((range) => (
                    <SelectItem key={range} value={String(range)}>
                      {t("occupancy.lastHours", { count: range })}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
          <OccupancyChart
            camera={current.camera}
            zone={current.zone}
            label={label === "all" ? undefined : label}
            hours={hours}
          />
        </div>
      )}
    </div>
  );
}

type OccupancyChartProps = {
  camera: string;
  zone: string;
  label?: string;
  hours: number;
};

function OccupancyChart({ camera, zone, label, hours }: OccupancyChartProps) {
  const { t } = useTranslation(["views/insights"]);
  const { theme, systemTheme } = useTheme();
  const formatTime = useToolTime();
  const params = new URLSearchParams({
    camera,
    zone,
    hours: String(hours),
    ...(label ? { label } : {}),
  });
  const { data } = useSWR<OccupancyHistory>(
    `smart/occupancy/history?${params.toString()}`,
    { refreshInterval: 60000 },
  );

  const series = useMemo(
    () => [
      {
        name: t("occupancy.most"),
        data: (data?.points ?? []).map((point) => ({
          x: point.time * 1000,
          y: point.max,
        })),
      },
      {
        name: t("occupancy.average"),
        data: (data?.points ?? []).map((point) => ({
          x: point.time * 1000,
          y: point.avg,
        })),
      },
    ],
    [data, t],
  );

  const options = useMemo(
    () => ({
      chart: {
        id: `occupancy-${camera}-${zone}`,
        toolbar: { show: false },
        zoom: { enabled: false },
        animations: { enabled: false },
      },
      colors: ["#5C7CFA", "#FAD75C"],
      stroke: { width: [2, 1], curve: "stepline" as const },
      dataLabels: { enabled: false },
      grid: { show: false },
      legend: { show: true, labels: { colors: "#6B6B6B" } },
      tooltip: {
        theme:
          (systemTheme || theme) === "dark"
            ? ("dark" as const)
            : ("light" as const),
        x: { formatter: (value: number) => formatTime(value / 1000) },
      },
      xaxis: {
        type: "datetime" as const,
        labels: {
          datetimeUTC: false,
          style: { colors: "#6B6B6B" },
          formatter: (value: string) =>
            // drop the seconds, whatever the clock style
            formatTime(Number(value) / 1000, "time").replace(
              /:\d\d(?=\D*$)/,
              "",
            ),
        },
      },
      yaxis: {
        min: 0,
        forceNiceScale: true,
        labels: {
          formatter: (value: number) => String(Math.round(value)),
          style: { colors: "#6B6B6B" },
        },
      },
    }),
    [camera, formatTime, systemTheme, theme, zone],
  );

  return (
    <div className="h-64 w-full">
      <Chart type="line" options={options} series={series} height="100%" />
    </div>
  );
}

export function Empty({ text }: { text: string }) {
  return (
    <div className="flex h-40 items-center justify-center rounded-lg border border-dashed text-sm text-muted-foreground">
      {text}
    </div>
  );
}

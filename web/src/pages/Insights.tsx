import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useIsAdmin } from "@/hooks/use-is-admin";
import OccupancyTab from "@/components/insights/OccupancyTab";
import AlertsTab from "@/components/insights/AlertsTab";
import VisitorsTab from "@/components/insights/VisitorsTab";
import PetsTab from "@/components/insights/PetsTab";
import ModelsTab from "@/components/insights/ModelsTab";

const TABS = ["occupancy", "alerts", "visitors", "pets", "models"] as const;
type Tab = (typeof TABS)[number];

/**
 * Insights (fork addition): zone occupancy, left behind and taken away
 * alerts, the visitor log, the pet finder, and detection models.
 */
export default function Insights() {
  const { t } = useTranslation(["views/insights"]);
  const isAdmin = useIsAdmin();
  const [searchParams, setSearchParams] = useSearchParams();
  const tabs = TABS.filter((tab) => tab !== "models" || isAdmin);
  const requested = searchParams.get("tab") as Tab | null;
  const tab: Tab =
    requested && tabs.includes(requested) ? requested : "occupancy";
  const camera = searchParams.get("camera") ?? undefined;

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  return (
    <div className="flex size-full flex-col gap-3 overflow-y-auto p-3">
      <div>
        <div className="text-lg font-medium">{t("title")}</div>
        <div className="text-sm text-muted-foreground">{t("description")}</div>
      </div>
      <Tabs
        value={tab}
        onValueChange={(value) => setSearchParams({ tab: value })}
      >
        <TabsList className="h-auto flex-wrap justify-start">
          {tabs.map((name) => (
            <TabsTrigger key={name} value={name}>
              {t(`tabs.${name}`)}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="occupancy">
          <OccupancyTab />
        </TabsContent>
        <TabsContent value="alerts">
          <AlertsTab camera={camera} />
        </TabsContent>
        <TabsContent value="visitors">
          <VisitorsTab />
        </TabsContent>
        <TabsContent value="pets">
          <PetsTab />
        </TabsContent>
        {isAdmin && (
          <TabsContent value="models">
            <ModelsTab />
          </TabsContent>
        )}
      </Tabs>
    </div>
  );
}

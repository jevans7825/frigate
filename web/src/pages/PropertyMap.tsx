import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { usePropertyMap } from "@/components/property-map/usePropertyMap";
import LiveMapTab from "@/components/property-map/LiveMapTab";
import CoverageTab from "@/components/property-map/CoverageTab";
import JourneysTab from "@/components/property-map/JourneysTab";
import SoundsTab from "@/components/property-map/SoundsTab";
import EditMapTab from "@/components/property-map/EditMapTab";

const TABS = ["live", "coverage", "journeys", "sounds", "edit"] as const;
type Tab = (typeof TABS)[number];

/**
 * Property map (fork addition): the cameras on a plan of the property, what
 * they cover, people followed from camera to camera, and where sounds came
 * from.
 */
export default function PropertyMap() {
  const { t } = useTranslation(["views/propertyMap"]);
  const isAdmin = useIsAdmin();
  const { data, mutate } = usePropertyMap();
  const [searchParams, setSearchParams] = useSearchParams();
  const tabs = TABS.filter((tab) => tab !== "edit" || isAdmin);
  const requested = searchParams.get("tab") as Tab | null;
  const tab: Tab = requested && tabs.includes(requested) ? requested : "live";
  // bumped after an image upload so the map image is fetched again
  const [imageVersion, setImageVersion] = useState(() => Date.now());

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  if (!data) {
    return <ActivityIndicator />;
  }

  const placed = Object.keys(data.layout.cameras).length > 0;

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
        {!placed && tab !== "edit" ? (
          <div className="flex flex-col items-center gap-3 p-8 text-center text-muted-foreground">
            <div>{isAdmin ? t("empty.admin") : t("empty.viewer")}</div>
            {isAdmin && (
              <Button
                variant="select"
                onClick={() => setSearchParams({ tab: "edit" })}
              >
                {t("empty.setUp")}
              </Button>
            )}
          </div>
        ) : (
          <>
            <TabsContent value="live">
              <LiveMapTab map={data} imageVersion={imageVersion} />
            </TabsContent>
            <TabsContent value="coverage">
              <CoverageTab map={data} imageVersion={imageVersion} />
            </TabsContent>
            <TabsContent value="journeys">
              <JourneysTab map={data} imageVersion={imageVersion} />
            </TabsContent>
            <TabsContent value="sounds">
              <SoundsTab map={data} imageVersion={imageVersion} />
            </TabsContent>
            {isAdmin && (
              <TabsContent value="edit">
                <EditMapTab
                  map={data}
                  imageVersion={imageVersion}
                  onSaved={(imageChanged) => {
                    if (imageChanged) {
                      setImageVersion(Date.now());
                    }

                    mutate();
                  }}
                />
              </TabsContent>
            )}
          </>
        )}
      </Tabs>
    </div>
  );
}

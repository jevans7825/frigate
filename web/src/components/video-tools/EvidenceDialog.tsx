import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { useApiHost } from "@/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { ReviewSegment } from "@/types/review";

// seconds on each side of the current moment when there's no review item
const AROUND_SECONDS = 30;

type EvidenceDialogProps = {
  camera: string;
  currentTime: number;
  reviewItem?: ReviewSegment;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

/**
 * Evidence pack (fork addition): download one zip with the video, object
 * snapshots, notes, metadata, and checksums for an incident.
 */
export default function EvidenceDialog({
  camera,
  currentTime,
  reviewItem,
  open,
  onOpenChange,
}: Readonly<EvidenceDialogProps>) {
  const { t } = useTranslation(["views/videoTools"]);
  const apiHost = useApiHost();
  const [source, setSource] = useState<"review" | "around">("around");
  const [otherCameras, setOtherCameras] = useState(false);

  useEffect(() => {
    if (open) {
      setSource(reviewItem ? "review" : "around");
    }
  }, [open, reviewItem]);

  const href = useMemo(() => {
    const params = new URLSearchParams();

    if (otherCameras) {
      params.set("include_other_cameras", "true");
    }

    if (source === "review" && reviewItem) {
      return `${apiHost}api/review/${reviewItem.id}/evidence.zip?${params}`;
    }

    const start = Math.floor(currentTime - AROUND_SECONDS);
    const end = Math.ceil(currentTime + AROUND_SECONDS);
    return `${apiHost}api/${camera}/start/${start}/end/${end}/evidence.zip?${params}`;
  }, [apiHost, camera, currentTime, otherCameras, reviewItem, source]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("evidence.title")}</DialogTitle>
          <DialogDescription>{t("evidence.description")}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <RadioGroup
            value={source}
            onValueChange={(value) => setSource(value as "review" | "around")}
          >
            {reviewItem && (
              <div className="flex items-center gap-2">
                <RadioGroupItem value="review" id="evidence-review" />
                <Label htmlFor="evidence-review">
                  {t("evidence.reviewItem")}
                </Label>
              </div>
            )}
            <div className="flex items-center gap-2">
              <RadioGroupItem value="around" id="evidence-around" />
              <Label htmlFor="evidence-around">
                {t("evidence.around", { seconds: AROUND_SECONDS * 2 })}
              </Label>
            </div>
          </RadioGroup>
          <div className="flex items-center gap-2">
            <Checkbox
              id="evidence-others"
              checked={otherCameras}
              onCheckedChange={(checked) => setOtherCameras(checked === true)}
            />
            <Label htmlFor="evidence-others">
              {t("evidence.otherCameras")}
            </Label>
          </div>
          <Button asChild variant="select">
            <a
              href={href}
              download
              data-testid="evidence-download"
              onClick={() => {
                toast.info(t("evidence.preparing"), { position: "top-center" });
                onOpenChange(false);
              }}
            >
              {t("evidence.download")}
            </a>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

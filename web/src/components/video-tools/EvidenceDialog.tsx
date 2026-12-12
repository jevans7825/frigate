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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { ReviewSegment } from "@/types/review";
import { useToolTime } from "./useToolTime";

// starting values; the person can change both
const DEFAULT_AROUND_SECONDS = 30;
const DEFAULT_REVIEW_PADDING = 5;
// a pack covers at most 30 minutes, so each side is capped at 15
const MAX_SIDE_SECONDS = 900;

type EvidenceDialogProps = {
  camera: string;
  currentTime: number;
  reviewItem?: ReviewSegment;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

function clampSeconds(value: string) {
  const parsed = Math.floor(Number(value));
  return isNaN(parsed) ? 0 : Math.min(Math.max(parsed, 0), MAX_SIDE_SECONDS);
}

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
  const formatTime = useToolTime();
  const [source, setSource] = useState<"review" | "around">("around");
  const [otherCameras, setOtherCameras] = useState(false);
  const [before, setBefore] = useState(DEFAULT_AROUND_SECONDS);
  const [after, setAfter] = useState(DEFAULT_AROUND_SECONDS);

  useEffect(() => {
    if (open) {
      setSource(reviewItem ? "review" : "around");
    }
  }, [open, reviewItem]);

  // each choice starts from its own sensible padding
  useEffect(() => {
    const seconds =
      source === "review" ? DEFAULT_REVIEW_PADDING : DEFAULT_AROUND_SECONDS;
    setBefore(seconds);
    setAfter(seconds);
  }, [source, open]);

  const range = useMemo(() => {
    if (source === "review" && reviewItem) {
      return {
        start: reviewItem.start_time - before,
        end: (reviewItem.end_time ?? Date.now() / 1000) + after,
      };
    }

    return { start: currentTime - before, end: currentTime + after };
  }, [after, before, currentTime, reviewItem, source]);

  const empty = range.end - range.start <= 0;

  const href = useMemo(() => {
    const params = new URLSearchParams();

    if (otherCameras) {
      params.set("include_other_cameras", "true");
    }

    if (source === "review" && reviewItem) {
      params.set("before", String(before));
      params.set("after", String(after));
      return `${apiHost}api/review/${reviewItem.id}/evidence.zip?${params}`;
    }

    const start = Math.floor(range.start);
    const end = Math.ceil(range.end);
    return `${apiHost}api/${camera}/start/${start}/end/${end}/evidence.zip?${params}`;
  }, [after, apiHost, before, camera, otherCameras, range, reviewItem, source]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>{t("evidence.title")}</DialogTitle>
          <DialogDescription>{t("evidence.description")}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          {reviewItem && (
            <RadioGroup
              value={source}
              onValueChange={(value) => setSource(value as "review" | "around")}
            >
              <div className="flex items-center gap-2">
                <RadioGroupItem value="review" id="evidence-review" />
                <Label htmlFor="evidence-review">
                  {t("evidence.reviewItem")}
                </Label>
              </div>
              <div className="flex items-center gap-2">
                <RadioGroupItem value="around" id="evidence-around" />
                <Label htmlFor="evidence-around">{t("evidence.moment")}</Label>
              </div>
            </RadioGroup>
          )}
          <div className="flex gap-4">
            <div className="flex flex-1 flex-col gap-1">
              <Label htmlFor="evidence-before">
                {source === "review"
                  ? t("evidence.beforeItem")
                  : t("evidence.before")}
              </Label>
              <Input
                id="evidence-before"
                type="number"
                min={0}
                max={MAX_SIDE_SECONDS}
                value={before}
                onChange={(e) => setBefore(clampSeconds(e.target.value))}
              />
            </div>
            <div className="flex flex-1 flex-col gap-1">
              <Label htmlFor="evidence-after">
                {source === "review"
                  ? t("evidence.afterItem")
                  : t("evidence.after")}
              </Label>
              <Input
                id="evidence-after"
                type="number"
                min={0}
                max={MAX_SIDE_SECONDS}
                value={after}
                onChange={(e) => setAfter(clampSeconds(e.target.value))}
              />
            </div>
          </div>
          <div
            className="text-sm text-muted-foreground"
            data-testid="evidence-range"
          >
            {formatTime(range.start)} - {formatTime(range.end, "time")}
          </div>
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
              aria-disabled={empty}
              data-testid="evidence-download"
              onClick={(e) => {
                if (empty) {
                  e.preventDefault();
                  return;
                }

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

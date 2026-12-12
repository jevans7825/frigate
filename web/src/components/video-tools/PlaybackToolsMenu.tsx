import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { isDesktop } from "react-device-detect";
import { LuWandSparkles } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ReviewSegment } from "@/types/review";
import EnhanceDialog from "./EnhanceDialog";
import EvidenceDialog from "./EvidenceDialog";
import ShareClipDialog from "./ShareClipDialog";

// how close the playhead must be to a review item to count as "in" it
const REVIEW_PADDING = 4;

type PlaybackToolsMenuProps = {
  camera: string;
  currentTime: number;
  cameras: string[];
  reviewItems?: ReviewSegment[];
  onOpenTool?: () => void;
};

type Tool = "enhance" | "share" | "evidence";

/**
 * Video tools for the History player (fork addition): enhance the current
 * frame, share a clip link, download an evidence pack, or open every camera
 * at this moment in the multi-angle player.
 */
export default function PlaybackToolsMenu({
  camera,
  currentTime,
  cameras,
  reviewItems,
  onOpenTool,
}: Readonly<PlaybackToolsMenuProps>) {
  const { t } = useTranslation(["views/videoTools"]);
  const navigate = useNavigate();
  const [tool, setTool] = useState<Tool>();
  // the moment the tool opened, so playback doesn't move it underneath
  const [toolTime, setToolTime] = useState(currentTime);

  const reviewItem = useMemo(
    () =>
      reviewItems?.find(
        (item) =>
          item.camera === camera &&
          item.start_time - REVIEW_PADDING <= toolTime &&
          (item.end_time ?? Infinity) + REVIEW_PADDING >= toolTime,
      ),
    [camera, reviewItems, toolTime],
  );

  const open = (next: Tool) => {
    setToolTime(currentTime);
    setTool(next);
    onOpenTool?.();
  };

  const close = (isOpen: boolean) => {
    if (!isOpen) {
      setTool(undefined);
    }
  };

  return (
    <>
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger asChild>
          <Button
            className="flex items-center gap-2"
            aria-label={t("tools.label")}
            size="sm"
            data-testid="playback-tools"
          >
            <LuWandSparkles className="size-5 text-secondary-foreground" />
            {isDesktop && (
              <div className="text-primary">{t("tools.label")}</div>
            )}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem
            className="cursor-pointer"
            onClick={() => open("enhance")}
          >
            {t("tools.enhance")}
          </DropdownMenuItem>
          <DropdownMenuItem
            className="cursor-pointer"
            onClick={() => open("share")}
          >
            {t("tools.share")}
          </DropdownMenuItem>
          <DropdownMenuItem
            className="cursor-pointer"
            onClick={() => open("evidence")}
          >
            {t("tools.evidence")}
          </DropdownMenuItem>
          {cameras.length > 1 && (
            <DropdownMenuItem
              className="cursor-pointer"
              onClick={() => {
                const others = cameras.filter((c) => c !== camera);
                const params = new URLSearchParams({
                  cameras: [camera, ...others].join(","),
                  t: String(Math.floor(currentTime)),
                });
                navigate(`/multiview?${params.toString()}`);
              }}
            >
              {t("tools.multiAngle")}
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <EnhanceDialog
        camera={camera}
        frameTime={toolTime}
        open={tool === "enhance"}
        onOpenChange={close}
      />
      <ShareClipDialog
        camera={camera}
        currentTime={toolTime}
        reviewItem={reviewItem}
        open={tool === "share"}
        onOpenChange={close}
      />
      <EvidenceDialog
        camera={camera}
        currentTime={toolTime}
        reviewItem={reviewItem}
        open={tool === "evidence"}
        onOpenChange={close}
      />
    </>
  );
}

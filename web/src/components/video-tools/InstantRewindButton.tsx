import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import { isDesktop } from "react-device-detect";
import { LuRotateCcw } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { RecordingStartingPoint } from "@/types/record";

// how far back each choice jumps, in seconds
const REWIND_STEPS = [10, 30, 60, 300];

type InstantRewindButtonProps = {
  camera: string;
  className?: string;
};

/**
 * Instant rewind (fork addition): jump from the live view straight into the
 * recording a few seconds or minutes ago, so "what just happened?" is one
 * tap instead of opening History and scrubbing back.
 */
export default function InstantRewindButton({
  camera,
  className,
}: Readonly<InstantRewindButtonProps>) {
  const { t } = useTranslation(["views/videoTools"]);
  const navigate = useNavigate();

  const rewind = useCallback(
    (seconds: number) => {
      navigate("review", {
        state: {
          severity: "alert",
          recording: {
            camera,
            startTime: Date.now() / 1000 - seconds,
            severity: "alert",
          } as RecordingStartingPoint,
        },
      });
    },
    [camera, navigate],
  );

  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <Button
          className={className ?? "flex items-center gap-2.5 rounded-lg"}
          aria-label={t("rewind.aria")}
          size="sm"
          data-testid="instant-rewind"
        >
          <LuRotateCcw className="size-5 text-secondary-foreground" />
          {isDesktop && <div className="text-primary">{t("rewind.label")}</div>}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        {REWIND_STEPS.map((seconds) => (
          <DropdownMenuItem
            key={seconds}
            className="cursor-pointer"
            onClick={() => rewind(seconds)}
          >
            {seconds < 60
              ? t("rewind.seconds", { seconds })
              : t("rewind.minutes", { count: seconds / 60 })}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

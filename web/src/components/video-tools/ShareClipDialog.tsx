import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { LuCopy, LuTrash2 } from "react-icons/lu";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { FrigateConfig } from "@/types/frigateConfig";
import { ReviewSegment } from "@/types/review";
import { ShareLink } from "@/types/videoTools";
import { useToolTime } from "./useToolTime";

const EXPIRY_CHOICES = [1, 6, 24, 72, 168];

type ShareClipDialogProps = {
  camera: string;
  currentTime: number;
  reviewItem?: ReviewSegment;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

function absoluteLink(apiHost: string, path: string) {
  return new URL(`${apiHost}${path}`, window.location.origin).toString();
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * Share a clip (fork addition): make an expiring link that plays one clip
 * without a Frigate login, and manage the links that are still active.
 */
export default function ShareClipDialog({
  camera,
  currentTime,
  reviewItem,
  open,
  onOpenChange,
}: Readonly<ShareClipDialogProps>) {
  const { t } = useTranslation(["views/videoTools"]);
  const apiHost = useApiHost();
  const isAdmin = useIsAdmin();
  const formatTime = useToolTime();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const settings = config?.video_tools?.share_links;
  const { data: links, mutate: refreshLinks } = useSWR<ShareLink[]>(
    open && isAdmin ? "share_links" : null,
  );

  const [before, setBefore] = useState(15);
  const [after, setAfter] = useState(15);
  const [useReview, setUseReview] = useState(false);
  const [title, setTitle] = useState("");
  const [expires, setExpires] = useState("24");
  const [created, setCreated] = useState<ShareLink>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setCreated(undefined);
      setUseReview(!!reviewItem?.end_time);
      setExpires(String(settings?.default_expiry_hours ?? 24));
    }
  }, [open, reviewItem, settings?.default_expiry_hours]);

  const range = useMemo(() => {
    if (useReview && reviewItem?.end_time) {
      return {
        start: reviewItem.start_time - 2,
        end: reviewItem.end_time + 2,
      };
    }

    return { start: currentTime - before, end: currentTime + after };
  }, [after, before, currentTime, reviewItem, useReview]);

  const expiryChoices = useMemo(() => {
    const max = settings?.max_expiry_hours ?? 168;
    const choices = EXPIRY_CHOICES.filter((hours) => hours <= max);
    const fallback = settings?.default_expiry_hours ?? 24;
    return choices.includes(fallback)
      ? choices
      : [...choices, fallback].sort((a, b) => a - b);
  }, [settings]);

  const create = useCallback(async () => {
    setBusy(true);

    try {
      const response = await axios.post<ShareLink>(`${camera}/share`, {
        start_time: range.start,
        end_time: range.end,
        expires_hours: Number(expires),
        title,
      });
      setCreated(response.data);
      refreshLinks();

      if (await copyText(absoluteLink(apiHost, response.data.path))) {
        toast.success(t("share.copied"), { position: "top-center" });
      }
    } catch (error) {
      const message = axios.isAxiosError(error)
        ? error.response?.data?.message
        : undefined;
      toast.error(message || t("share.failed"), { position: "top-center" });
    } finally {
      setBusy(false);
    }
  }, [apiHost, camera, expires, range, refreshLinks, t, title]);

  const revoke = useCallback(
    async (id: string) => {
      await axios.delete(`share_links/${id}`);
      refreshLinks();

      if (created?.id === id) {
        setCreated(undefined);
      }

      toast.success(t("share.revoked"), { position: "top-center" });
    },
    [created, refreshLinks, t],
  );

  const expiryLabel = (hours: number) =>
    hours % 24 === 0 && hours >= 24
      ? t("share.days", { count: hours / 24 })
      : t("share.hours", { count: hours });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[95dvh] max-w-xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("share.title")}</DialogTitle>
          <DialogDescription>{t("share.description")}</DialogDescription>
        </DialogHeader>
        {settings && !settings.enabled ? (
          <div className="text-sm text-muted-foreground">
            {t("share.disabled")}
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            {reviewItem?.end_time && (
              <div className="flex items-center gap-2">
                <Checkbox
                  id="share-review"
                  checked={useReview}
                  onCheckedChange={(checked) => setUseReview(checked === true)}
                />
                <Label htmlFor="share-review">{t("share.useReviewItem")}</Label>
              </div>
            )}
            {!useReview && (
              <div className="flex gap-4">
                <div className="flex flex-1 flex-col gap-1">
                  <Label htmlFor="share-before">{t("share.before")}</Label>
                  <Input
                    id="share-before"
                    type="number"
                    min={0}
                    max={300}
                    value={before}
                    onChange={(e) => setBefore(Number(e.target.value) || 0)}
                  />
                </div>
                <div className="flex flex-1 flex-col gap-1">
                  <Label htmlFor="share-after">{t("share.after")}</Label>
                  <Input
                    id="share-after"
                    type="number"
                    min={1}
                    max={300}
                    value={after}
                    onChange={(e) => setAfter(Number(e.target.value) || 0)}
                  />
                </div>
              </div>
            )}
            <div className="text-sm text-muted-foreground">
              {formatTime(range.start)} - {formatTime(range.end, "time")}
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="share-title">{t("share.linkTitle")}</Label>
              <Input
                id="share-title"
                maxLength={100}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </div>
            <div className="flex flex-col gap-1">
              <Label>{t("share.expires")}</Label>
              <Select value={expires} onValueChange={setExpires}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {expiryChoices.map((hours) => (
                    <SelectItem key={hours} value={String(hours)}>
                      {expiryLabel(hours)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <Button
              variant="select"
              disabled={busy}
              onClick={create}
              data-testid="share-create"
            >
              {t("share.create")}
            </Button>
            {created && (
              <div className="flex items-center gap-2 rounded-md bg-secondary p-2">
                <Input
                  readOnly
                  value={absoluteLink(apiHost, created.path)}
                  onFocus={(e) => e.target.select()}
                  data-testid="share-url"
                />
                <Button
                  size="sm"
                  aria-label={t("share.copy")}
                  onClick={async () => {
                    if (await copyText(absoluteLink(apiHost, created.path))) {
                      toast.success(t("share.copied"), {
                        position: "top-center",
                      });
                    }
                  }}
                >
                  <LuCopy className="size-4" />
                </Button>
              </div>
            )}
            {isAdmin && (
              <div className="flex flex-col gap-2">
                <div className="text-sm font-medium">{t("share.active")}</div>
                {!links?.length && (
                  <div className="text-sm text-muted-foreground">
                    {t("share.noActive")}
                  </div>
                )}
                {links?.map((link) => (
                  <div
                    key={link.id}
                    className="flex items-center justify-between gap-2 rounded-md bg-secondary px-3 py-2 text-sm"
                  >
                    <div className="min-w-0">
                      <div className="truncate">
                        {link.title || link.camera.replaceAll("_", " ")} ·{" "}
                        {formatTime(link.start_time)}
                      </div>
                      <div className="text-xs text-muted-foreground">
                        {t("share.expiresAt", {
                          time: formatTime(link.expires_at),
                        })}{" "}
                        · {t("share.views", { count: link.views })}
                      </div>
                    </div>
                    <div className="flex shrink-0 gap-1">
                      <Button
                        size="sm"
                        aria-label={t("share.copy")}
                        onClick={() =>
                          copyText(absoluteLink(apiHost, link.path)).then(
                            (ok) =>
                              ok &&
                              toast.success(t("share.copied"), {
                                position: "top-center",
                              }),
                          )
                        }
                      >
                        <LuCopy className="size-4" />
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        aria-label={t("share.revoke")}
                        onClick={() => revoke(link.id)}
                      >
                        <LuTrash2 className="size-4" />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

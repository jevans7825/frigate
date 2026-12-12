import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import axios from "axios";
import { toast } from "sonner";
import { FaTimes } from "react-icons/fa";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { EventNote, EventTagCount } from "@/types/eventNote";

type EventNotesSectionProps = {
  eventId: string;
  setInputFocused?: (focused: boolean) => void;
};

/**
 * A person's own notes and tags for a tracked object, such as "parcel" or
 * "police report". Stored apart from the AI description so neither
 * overwrites the other.
 */
export default function EventNotesSection({
  eventId,
  setInputFocused,
}: EventNotesSectionProps) {
  const { t } = useTranslation(["views/explore"]);
  const {
    data: note,
    mutate,
    isLoading,
  } = useSWR<EventNote>(`events/${eventId}/notes`, {
    revalidateOnFocus: false,
  });
  const { data: knownTags } = useSWR<EventTagCount[]>("events/notes/tags", {
    revalidateOnFocus: false,
  });

  const [notes, setNotes] = useState("");
  const [tagInput, setTagInput] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setNotes(note?.notes ?? "");
  }, [note]);

  const save = useCallback(
    async (update: { notes?: string; tags?: string[] }) => {
      setSaving(true);

      try {
        const response = await axios.put<EventNote>(
          `events/${eventId}/notes`,
          update,
        );
        await mutate(response.data, { revalidate: false });
        toast.success(t("details.notes.saved"), { position: "top-center" });
      } catch {
        toast.error(t("details.notes.saveFailed"), { position: "top-center" });
      } finally {
        setSaving(false);
      }
    },
    [eventId, mutate, t],
  );

  const tags = useMemo(() => note?.tags ?? [], [note]);

  const addTag = useCallback(
    (value: string) => {
      const clean = value.trim().toLowerCase();
      setTagInput("");

      if (!clean || tags.includes(clean)) {
        return;
      }

      save({ tags: [...tags, clean] });
    },
    [save, tags],
  );

  const removeTag = useCallback(
    (tag: string) => save({ tags: tags.filter((item) => item !== tag) }),
    [save, tags],
  );

  const suggestions = (knownTags ?? [])
    .map((item) => item.tag)
    .filter((tag) => !tags.includes(tag))
    .slice(0, 6);

  if (isLoading) {
    return <ActivityIndicator className="size-4" />;
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1.5">
        <div className="text-sm text-primary/40">{t("details.notes.tags")}</div>
        <div className="flex flex-wrap items-center gap-2">
          {tags.map((tag) => (
            <Badge key={tag} variant="secondary" className="gap-1">
              {tag}
              <button
                aria-label={t("details.notes.removeTag", { tag })}
                className="text-primary/60 hover:text-primary"
                disabled={saving}
                onClick={() => removeTag(tag)}
              >
                <FaTimes className="size-2.5" />
              </button>
            </Badge>
          ))}
          <Input
            className="h-7 w-36 text-xs"
            placeholder={t("details.notes.addTag")}
            value={tagInput}
            disabled={saving}
            onChange={(e) => setTagInput(e.target.value)}
            onFocus={() => setInputFocused?.(true)}
            onBlur={() => setInputFocused?.(false)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === ",") {
                e.preventDefault();
                addTag(tagInput);
              }
            }}
          />
        </div>
        {suggestions.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {suggestions.map((tag) => (
              <button
                key={tag}
                className="rounded-full border px-2 py-0.5 text-xs text-primary/60 hover:text-primary"
                disabled={saving}
                onClick={() => addTag(tag)}
              >
                + {tag}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="flex flex-col gap-1.5">
        <div className="text-sm text-primary/40">
          {t("details.notes.label")}
        </div>
        <Textarea
          className="h-20 md:text-sm"
          placeholder={t("details.notes.placeholder")}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          onFocus={() => setInputFocused?.(true)}
          onBlur={() => setInputFocused?.(false)}
        />
        {notes !== (note?.notes ?? "") && (
          <div className="flex justify-end gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={saving}
              onClick={() => setNotes(note?.notes ?? "")}
            >
              {t("button.cancel", { ns: "common" })}
            </Button>
            <Button
              size="sm"
              variant="select"
              disabled={saving}
              onClick={() => save({ notes })}
            >
              {t("button.save", { ns: "common" })}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

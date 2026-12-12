import { useCallback } from "react";
import useSWR from "swr";
import { FrigateConfig } from "@/types/frigateConfig";
import { use24HourTime, useTimezone } from "@/hooks/use-date-utils";
import { useDateLocale } from "@/hooks/use-date-locale";
import { formatUnixTimestampToDateTime } from "@/utils/dateUtil";

/** Formats timestamps for the video tools in the user's zone and clock style. */
export function useToolTime() {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const timezone = useTimezone(config);
  const is24Hour = use24HourTime(config);
  const locale = useDateLocale();

  return useCallback(
    (timestamp: number, style: "time" | "dateTime" = "dateTime") => {
      const time = is24Hour ? "HH:mm:ss" : "h:mm:ss a";

      return formatUnixTimestampToDateTime(timestamp, {
        timezone,
        locale,
        date_format: style === "time" ? time : `MMM d, ${time}`,
      });
    },
    [is24Hour, locale, timezone],
  );
}

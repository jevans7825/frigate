import useSWR from "swr";
import { Journey, PropertyMapResponse } from "@/types/propertyMap";

/** The saved property map layout and settings. */
export function usePropertyMap() {
  return useSWR<PropertyMapResponse>("property-map", {
    revalidateOnFocus: false,
  });
}

/** The start of a "day" or "week" period, as a unix timestamp. */
export function periodAfter(period: string): number {
  const now = Date.now() / 1000;
  return period === "week" ? now - 7 * 86400 : now - 86400;
}

/** Where to open the multi-angle player to play a journey. */
export function journeyPlayerUrl(journey: Journey): string {
  const params = new URLSearchParams({
    journey: journey.segments[0].event_id,
    cameras: [...new Set(journey.cameras)].join(","),
    t: String(Math.floor(journey.start_time - 3)),
  });
  return `/multiview?${params.toString()}`;
}

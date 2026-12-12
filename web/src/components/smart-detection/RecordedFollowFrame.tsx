import { ReactNode, useEffect, useRef, useState } from "react";
import useSWR from "swr";
import { TimeRange } from "@/types/timeline";
import {
  FollowTransform,
  RecordedTrack,
  followTransform,
  movedEnough,
  pickTarget,
  recordedBoxes,
} from "./followMath";

const TICK_MS = 300;
const HOLD_S = 3;

type RecordedFollowFrameProps = {
  camera: string;
  enabled: boolean;
  timeRange: TimeRange;
  // the playback time of this camera's player
  getTime: () => number | undefined;
  // follow only these tracked objects, such as one person's journey
  onlyIds?: string[];
  children: ReactNode;
};

/**
 * Virtual PTZ for recorded footage (fork addition): zooms and pans its
 * player along the stored path of a followed object.
 */
export default function RecordedFollowFrame({
  camera,
  enabled,
  timeRange,
  getTime,
  onlyIds,
  children,
}: RecordedFollowFrameProps) {
  const frameRef = useRef<HTMLDivElement>(null);
  const { data } = useSWR<{ max_zoom: number; tracks: RecordedTrack[] }>(
    enabled
      ? `smart/follow/${camera}/recorded?after=${timeRange.after}&before=${timeRange.before}`
      : null,
    { revalidateOnFocus: false },
  );
  const [transform, setTransform] = useState<FollowTransform>();
  const targetId = useRef<string | undefined>(undefined);
  const lastSeen = useRef(0);

  useEffect(() => {
    if (!enabled || !data) {
      setTransform(undefined);
      targetId.current = undefined;
      return;
    }

    const interval = setInterval(() => {
      const time = getTime();
      const frame = frameRef.current;

      if (time === undefined || !frame) {
        return;
      }

      const tracks = onlyIds
        ? data.tracks.filter((track) => onlyIds.includes(track.id))
        : data.tracks;
      const target = pickTarget(recordedBoxes(tracks, time), targetId.current);

      if (!target) {
        if (Math.abs(time - lastSeen.current) > HOLD_S) {
          targetId.current = undefined;
          setTransform(undefined);
        }

        return;
      }

      targetId.current = target.id;
      lastSeen.current = time;
      const width = frame.clientWidth;
      const height = frame.clientHeight;
      const next = followTransform({
        box: target.box,
        detectWidth: 1,
        detectHeight: 1,
        frame: { x: 0, y: 0, width, height },
        wrapperWidth: width,
        wrapperHeight: height,
        contentWidth: width,
        contentHeight: height,
        maxZoom: data.max_zoom,
      });

      setTransform((last) => (movedEnough(last, next) ? next : last));
    }, TICK_MS);

    return () => clearInterval(interval);
  }, [data, enabled, getTime, onlyIds]);

  // only the video is zoomed, so the player's controls stay in place
  return (
    <div
      ref={frameRef}
      className="relative size-full overflow-hidden [&_video]:origin-top-left [&_video]:transition-transform [&_video]:duration-500 [&_video]:ease-out [&_video]:[transform:var(--follow-transform)]"
      style={
        {
          "--follow-transform": transform
            ? `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})`
            : "none",
        } as React.CSSProperties
      }
    >
      {children}
    </div>
  );
}

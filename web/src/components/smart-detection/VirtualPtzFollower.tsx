import { RefObject, useEffect, useRef } from "react";
import useSWR from "swr";
import { useControls, useTransformContext } from "react-zoom-pan-pinch";
import { FollowState } from "@/types/smartDetection";
import {
  FollowTransform,
  followTransform,
  movedEnough,
  pickTarget,
} from "./followMath";

// how often the object boxes are fetched
const POLL_MS = 500;
// how long the view stays put after the object is gone
const HOLD_MS = 3000;
const ANIMATION_MS = 600;

type VirtualPtzFollowerProps = {
  camera: string;
  enabled: boolean;
  // the element the video fills, inside the zoomable content
  frameRef: RefObject<HTMLDivElement | null>;
};

/**
 * Virtual PTZ (fork addition): pans and zooms the live view to follow an
 * object, using the zoom the live view already has. It renders nothing.
 */
export default function VirtualPtzFollower({
  camera,
  enabled,
  frameRef,
}: VirtualPtzFollowerProps) {
  const { setTransform, resetTransform } = useControls();
  const context = useTransformContext();
  const { data } = useSWR<FollowState>(
    enabled ? `smart/follow/${camera}` : null,
    { refreshInterval: POLL_MS, revalidateOnFocus: false, dedupingInterval: 0 },
  );
  const targetId = useRef<string | undefined>(undefined);
  const lastSeen = useRef(0);
  const lastTransform = useRef<FollowTransform | undefined>(undefined);

  useEffect(() => {
    if (!enabled) {
      targetId.current = undefined;
      lastTransform.current = undefined;
      resetTransform(ANIMATION_MS);
    }
  }, [enabled, resetTransform]);

  useEffect(() => {
    if (!enabled || !data) {
      return;
    }

    const wrapper = context.wrapperComponent;
    const content = context.contentComponent;
    const frame = frameRef.current;

    if (!wrapper || !content || !frame || !data.width || !data.height) {
      return;
    }

    const target = pickTarget(data.objects, targetId.current);
    const now = Date.now();

    if (!target) {
      if (lastTransform.current && now - lastSeen.current > HOLD_MS) {
        targetId.current = undefined;
        lastTransform.current = undefined;
        resetTransform(ANIMATION_MS);
      }

      return;
    }

    targetId.current = target.id;
    lastSeen.current = now;

    // measure without the current zoom
    const scale = context.transformState.scale || 1;
    const contentRect = content.getBoundingClientRect();
    const frameRect = frame.getBoundingClientRect();
    const next = followTransform({
      box: target.box,
      detectWidth: data.width,
      detectHeight: data.height,
      frame: {
        x: (frameRect.left - contentRect.left) / scale,
        y: (frameRect.top - contentRect.top) / scale,
        width: frameRect.width / scale,
        height: frameRect.height / scale,
      },
      wrapperWidth: wrapper.clientWidth,
      wrapperHeight: wrapper.clientHeight,
      contentWidth: contentRect.width / scale,
      contentHeight: contentRect.height / scale,
      maxZoom: data.max_zoom,
    });

    if (movedEnough(lastTransform.current, next)) {
      lastTransform.current = next;
      setTransform(next.x, next.y, next.scale, ANIMATION_MS, "easeOut");
    }
  }, [context, data, enabled, frameRef, resetTransform, setTransform]);

  return null;
}

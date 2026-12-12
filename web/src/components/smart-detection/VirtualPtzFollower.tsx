import { RefObject, useEffect, useRef, useState } from "react";
import useSWR from "swr";
import axios from "axios";
import { HandoffResponse } from "@/types/propertyMap";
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
// how long a lost object is looked for on other cameras
const HANDOFF_WAIT_MS = 45_000;
const HANDOFF_POLL_MS = 1000;

type VirtualPtzFollowerProps = {
  camera: string;
  enabled: boolean;
  // the element the video fills, inside the zoomable content
  frameRef: RefObject<HTMLDivElement | null>;
  // an object to follow first, such as one handed off from another camera
  initialTargetId?: string;
  // when the followed object leaves, look for it on other cameras
  crossCamera?: boolean;
  onHandoff?: (camera: string, objectId: string) => void;
};

/**
 * Virtual PTZ (fork addition): pans and zooms the live view to follow an
 * object, using the zoom the live view already has. It renders nothing.
 */
export default function VirtualPtzFollower({
  camera,
  enabled,
  frameRef,
  initialTargetId,
  crossCamera = false,
  onHandoff,
}: VirtualPtzFollowerProps) {
  const { setTransform, resetTransform } = useControls();
  const context = useTransformContext();
  const { data } = useSWR<FollowState>(
    enabled ? `smart/follow/${camera}` : null,
    { refreshInterval: POLL_MS, revalidateOnFocus: false, dedupingInterval: 0 },
  );
  const targetId = useRef<string | undefined>(initialTargetId);
  const lastSeen = useRef(Date.now());
  // the followed object that left view, while it is looked for elsewhere
  const [lostId, setLostId] = useState<string>();
  const lastTransform = useRef<FollowTransform | undefined>(undefined);

  useEffect(() => {
    if (!enabled) {
      targetId.current = undefined;
      lastTransform.current = undefined;
      setLostId(undefined);
      resetTransform(ANIMATION_MS);
    }
  }, [enabled, resetTransform]);

  // cross-camera: ask where the lost object went until it turns up
  useEffect(() => {
    if (!enabled || !lostId) {
      return;
    }

    const started = Date.now();
    let stopped = false;

    const check = async () => {
      if (Date.now() - started > HANDOFF_WAIT_MS) {
        // it didn't turn up; follow whatever is in view again
        targetId.current = undefined;
        lastTransform.current = undefined;
        setLostId(undefined);
        resetTransform(ANIMATION_MS);
        return;
      }

      try {
        const { data: found } = await axios.get<HandoffResponse>(
          `property-map/handoff/${lostId}`,
        );

        if (stopped || !found.found) {
          return;
        }

        if (found.camera === camera) {
          // back on this camera as a new track
          targetId.current = found.object_id;
          setLostId(undefined);
        } else {
          onHandoff?.(found.camera, found.object_id);
        }
      } catch {
        // try again on the next poll
      }
    };

    const interval = setInterval(check, HANDOFF_POLL_MS);
    return () => {
      stopped = true;
      clearInterval(interval);
    };
  }, [camera, enabled, lostId, onHandoff, resetTransform]);

  useEffect(() => {
    if (!enabled || !data) {
      return;
    }

    const now = Date.now();
    const followed = targetId.current
      ? data.objects.find((obj) => obj.id === targetId.current)
      : undefined;

    if (crossCamera && targetId.current && !followed) {
      // hold the view while the object is looked for on other cameras
      if (!lostId && now - lastSeen.current > HOLD_MS / 3) {
        setLostId(targetId.current);
      }

      return;
    }

    if (followed && lostId) {
      setLostId(undefined);
    }

    const target = followed ?? pickTarget(data.objects, targetId.current);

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

    const wrapper = context.wrapperComponent;
    const content = context.contentComponent;
    const frame = frameRef.current;

    if (!wrapper || !content || !frame || !data.width || !data.height) {
      return;
    }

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
  }, [
    context,
    crossCamera,
    data,
    enabled,
    frameRef,
    lostId,
    resetTransform,
    setTransform,
  ]);

  return null;
}

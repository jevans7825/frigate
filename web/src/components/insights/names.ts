import { useCallback } from "react";
import { useNavigate } from "react-router-dom";
import useSWR from "swr";
import { RecordingStartingPoint } from "@/types/record";
import { FrigateConfig } from "@/types/frigateConfig";

/** A function that gives a camera's friendly name, or a tidied up name. */
export function useCameraFriendlyName() {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });

  return useCallback(
    (camera: string) =>
      config?.cameras?.[camera]?.friendly_name || camera.replaceAll("_", " "),
    [config],
  );
}

/** A function that opens History for a camera at a time. */
export function useOpenInHistory() {
  const navigate = useNavigate();

  return useCallback(
    (camera: string, startTime: number) => {
      navigate("/review", {
        state: {
          severity: "alert",
          recording: {
            camera,
            startTime,
            severity: "alert",
          } as RecordingStartingPoint,
        },
      });
    },
    [navigate],
  );
}

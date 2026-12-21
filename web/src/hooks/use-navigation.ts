import { ENV } from "@/env";
import { FrigateConfig } from "@/types/frigateConfig";
import { NavData } from "@/types/navigation";
import { useMemo } from "react";
import { isDesktop } from "react-device-detect";
import { FaCompactDisc, FaVideo } from "react-icons/fa";
import { IoSearch } from "react-icons/io5";
import {
  LuAudioLines,
  LuCarFront,
  LuClapperboard,
  LuConstruction,
  LuLayoutGrid,
  LuMap,
  LuRadar,
} from "react-icons/lu";
import { MdCategory, MdChat, MdVideoLibrary } from "react-icons/md";
import { TbFaceId } from "react-icons/tb";
import useSWR from "swr";
import { useIsAdmin } from "./use-is-admin";

export const ID_LIVE = 1;
export const ID_REVIEW = 2;
export const ID_EXPLORE = 3;
export const ID_EXPORT = 4;
export const ID_PLAYGROUND = 5;
export const ID_FACE_LIBRARY = 6;
export const ID_CLASSIFICATION = 7;
export const ID_CHAT = 8;
// fork additions
export const ID_MULTIVIEW = 101;
export const ID_AUDIO = 102;
export const ID_HIGHLIGHTS = 103;
export const ID_INSIGHTS = 104;
export const ID_PROPERTY_MAP = 105;
export const ID_PLATES = 106;

export default function useNavigation(
  variant: "primary" | "secondary" = "primary",
) {
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const isAdmin = useIsAdmin();

  const hasChatAgent = useMemo(
    () =>
      Object.values(config?.genai ?? {}).some((agent) =>
        agent?.roles?.includes("chat"),
      ),
    [config?.genai],
  );

  const hasRecordingCameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {}).some(
        (camera) => camera.enabled_in_config && camera.record.enabled_in_config,
      ),
    [config?.cameras],
  );

  const hasPlates = !!config?.lpr?.enabled || !!config?.plate_zoom?.enabled;
  const hasAudioCameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {}).some(
        (camera) => camera.enabled_in_config && camera.audio.enabled_in_config,
      ),
    [config?.cameras],
  );

  return useMemo(
    () =>
      [
        {
          id: ID_LIVE,
          variant,
          icon: FaVideo,
          title: "menu.live.title",
          url: "/",
        },
        {
          id: ID_REVIEW,
          variant,
          icon: MdVideoLibrary,
          title: "menu.review",
          url: "/review",
        },
        {
          id: ID_EXPLORE,
          variant,
          icon: IoSearch,
          title: "menu.explore",
          url: "/explore",
        },
        {
          id: ID_EXPORT,
          variant,
          icon: FaCompactDisc,
          title: "menu.export",
          url: "/export",
        },
        {
          id: ID_MULTIVIEW,
          variant,
          icon: LuLayoutGrid,
          title: "views/videoTools:nav.multiview",
          url: "/multiview",
          enabled: hasRecordingCameras,
        },
        {
          id: ID_AUDIO,
          variant,
          icon: LuAudioLines,
          title: "views/videoTools:nav.audio",
          url: "/audio",
          enabled: hasAudioCameras,
        },
        {
          id: ID_HIGHLIGHTS,
          variant,
          icon: LuClapperboard,
          title: "views/videoTools:nav.highlights",
          url: "/highlights",
          enabled: hasRecordingCameras,
        },
        {
          id: ID_INSIGHTS,
          variant,
          icon: LuRadar,
          title: "views/insights:nav",
          url: "/insights",
        },
        {
          id: ID_PROPERTY_MAP,
          variant,
          icon: LuMap,
          title: "views/propertyMap:nav",
          url: "/map",
        },
        {
          id: ID_PLATES,
          variant,
          icon: LuCarFront,
          title: "views/plates:nav",
          url: "/plates",
          enabled: hasPlates,
        },
        {
          id: ID_PLAYGROUND,
          variant,
          icon: LuConstruction,
          title: "menu.uiPlayground",
          url: "/playground",
          enabled: ENV !== "production",
        },
        {
          id: ID_FACE_LIBRARY,
          variant,
          icon: TbFaceId,
          title: "menu.faceLibrary",
          url: "/faces",
          enabled: isDesktop && config?.face_recognition.enabled && isAdmin,
        },
        {
          id: ID_CLASSIFICATION,
          variant,
          icon: MdCategory,
          title: "menu.classification",
          url: "/classification",
          enabled: isDesktop && isAdmin,
        },
        {
          id: ID_CHAT,
          variant,
          icon: MdChat,
          title: "menu.chat",
          url: "/chat",
          enabled: isDesktop && isAdmin && hasChatAgent,
        },
      ] as NavData[],
    [
      config?.face_recognition?.enabled,
      hasChatAgent,
      variant,
      isAdmin,
      hasRecordingCameras,
      hasPlates,
      hasAudioCameras,
    ],
  );
}

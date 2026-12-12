import { LocatedSound } from "@/types/propertyMap";
import { getTranslatedLabel } from "@/utils/i18n";

type SoundMarkerProps = {
  sound: LocatedSound;
  unit: number;
  active?: boolean;
  selected?: boolean;
  onClick?: () => void;
};

/** Where a sound likely came from: a dot, and a circle for how sure that is. */
export default function SoundMarker({
  sound,
  unit,
  active = false,
  selected = false,
  onClick,
}: SoundMarkerProps) {
  if (sound.x === null || sound.y === null) {
    return null;
  }

  const color = selected ? "#f59e0b" : "#f97316";

  return (
    <g
      data-testid={`map-sound-${sound.id}`}
      className={onClick ? "cursor-pointer" : undefined}
      onClick={onClick}
    >
      <title>{getTranslatedLabel(sound.label, "audio")}</title>
      {sound.radius !== null && (
        <circle
          cx={sound.x}
          cy={sound.y}
          r={sound.radius}
          fill={color}
          fillOpacity={selected ? 0.25 : 0.12}
          stroke={color}
          strokeOpacity={0.5}
          strokeDasharray={`${unit * 0.6} ${unit * 0.4}`}
          strokeWidth={unit * 0.2}
        />
      )}
      {active && (
        <circle
          cx={sound.x}
          cy={sound.y}
          r={unit}
          fill="none"
          stroke={color}
          strokeWidth={unit * 0.4}
        >
          <animate
            attributeName="r"
            from={unit}
            to={unit * 6}
            dur="1.4s"
            repeatCount="indefinite"
          />
          <animate
            attributeName="opacity"
            from="1"
            to="0"
            dur="1.4s"
            repeatCount="indefinite"
          />
        </circle>
      )}
      <circle
        cx={sound.x}
        cy={sound.y}
        r={unit * (selected ? 1.4 : 1)}
        fill={color}
        stroke="white"
        strokeWidth={unit * 0.25}
      />
      <text
        x={sound.x}
        y={sound.y - unit * 2}
        textAnchor="middle"
        fontSize={unit * 1.8}
        className="fill-white"
        stroke="black"
        strokeOpacity={0.7}
        strokeWidth={unit * 0.3}
        paintOrder="stroke"
      >
        {getTranslatedLabel(sound.label, "audio")}
      </text>
    </g>
  );
}

import { MapPin } from "lucide-react";
import type { MapPoint } from "@/lib/api";
import { EmptyState, Label } from "@/components/ui";

// India bounding box used for the equirectangular plot. The panel is an honest
// coordinate scatter over this box rather than a decorative basemap: it plots
// only the gazetteer positions the engine actually recognised.
const MIN_LON = 68;
const MAX_LON = 98;
const MIN_LAT = 6;
const MAX_LAT = 38;
const WIDTH = 660;
const HEIGHT = 720;

function project(latitude: number, longitude: number): { x: number; y: number } {
  const x = ((longitude - MIN_LON) / (MAX_LON - MIN_LON)) * WIDTH;
  const y = ((MAX_LAT - latitude) / (MAX_LAT - MIN_LAT)) * HEIGHT;
  return { x, y };
}

const GRATICULE_LON = [70, 75, 80, 85, 90, 95];
const GRATICULE_LAT = [10, 15, 20, 25, 30, 35];

export default function DossierMap({
  points,
  centre,
}: {
  points: MapPoint[];
  centre?: { latitude: number; longitude: number } | null;
}) {
  if (points.length === 0) {
    return (
      <div className="p-5">
        <EmptyState
          icon={MapPin}
          message="None of this dossier's incident locations could be resolved to a known place, so nothing can be plotted. The map never guesses a position."
        />
      </div>
    );
  }

  const centrePoint = centre ?? {
    latitude: points.reduce((sum, p) => sum + p.latitude, 0) / points.length,
    longitude: points.reduce((sum, p) => sum + p.longitude, 0) / points.length,
  };
  const view = project(centrePoint.latitude, centrePoint.longitude);

  return (
    <div className="grid gap-0 lg:grid-cols-[1fr_18rem]">
      <div className="border-b border-ink-800 p-4 lg:border-b-0 lg:border-r">
        <svg
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          className="h-auto w-full"
          role="img"
          aria-label={`Geospatial plot of ${points.length} located reports`}
        >
          {/* Graticule */}
          {GRATICULE_LON.map((lon) => {
            const { x } = project(centrePoint.latitude, lon);
            return (
              <line
                key={`lon-${lon}`}
                x1={x}
                y1={0}
                x2={x}
                y2={HEIGHT}
                stroke="#232a33"
                strokeWidth={1}
              />
            );
          })}
          {GRATICULE_LAT.map((lat) => {
            const { y } = project(lat, centrePoint.longitude);
            return (
              <line
                key={`lat-${lat}`}
                x1={0}
                y1={y}
                x2={WIDTH}
                y2={y}
                stroke="#232a33"
                strokeWidth={1}
              />
            );
          })}

          {/* Axis labels */}
          {GRATICULE_LON.map((lon) => {
            const { x } = project(centrePoint.latitude, lon);
            return (
              <text
                key={`lon-label-${lon}`}
                x={x + 4}
                y={HEIGHT - 8}
                fill="#5b6675"
                fontSize={11}
                fontFamily="monospace"
              >
                {lon}°E
              </text>
            );
          })}
          {GRATICULE_LAT.map((lat) => {
            const { y } = project(lat, centrePoint.longitude);
            return (
              <text
                key={`lat-label-${lat}`}
                x={6}
                y={y - 4}
                fill="#5b6675"
                fontSize={11}
                fontFamily="monospace"
              >
                {lat}°N
              </text>
            );
          })}

          {/* Dossier centroid */}
          <circle cx={view.x} cy={view.y} r={4} fill="none" stroke="#9aa4b2" strokeDasharray="3 3" />

          {/* Incident points */}
          {points.map((point, index) => {
            const { x, y } = project(point.latitude, point.longitude);
            return (
              <g key={`${point.submission_id}-${index}`}>
                <circle cx={x} cy={y} r={11} fill="#f0a83c" fillOpacity={0.12} />
                <circle cx={x} cy={y} r={5.5} fill="#f0a83c" stroke="#0c0f14" strokeWidth={1.5}>
                  <title>
                    {`[${point.reference_code ?? "unref"}] ${point.place} — ${
                      point.category_label ?? point.category ?? "uncategorised"
                    }`}
                  </title>
                </circle>
                <text
                  x={x + 11}
                  y={y + 4}
                  fill="#cfd6df"
                  fontSize={11}
                  fontFamily="monospace"
                >
                  {point.reference_code ?? point.place}
                </text>
              </g>
            );
          })}
        </svg>
        <p className="mt-2 font-mono text-[10px] uppercase tracking-[0.14em] text-ink-600">
          Equirectangular plot · bounding box {MIN_LAT}–{MAX_LAT}°N, {MIN_LON}–{MAX_LON}°E
        </p>
      </div>

      <ul className="divide-y divide-ink-800">
        {points.map((point, index) => (
          <li key={`${point.submission_id}-legend-${index}`} className="flex items-start gap-3 px-5 py-3">
            <span className="mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full bg-saffron-400" />
            <div className="min-w-0">
              <p className="truncate text-sm text-ink-100">{point.place}</p>
              <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
                {point.reference_code && <Label className="text-saffron-400">{point.reference_code}</Label>}
                <Label>{point.category_label ?? point.category ?? "uncategorised"}</Label>
                <Label>
                  {point.latitude.toFixed(3)}, {point.longitude.toFixed(3)}
                </Label>
              </div>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

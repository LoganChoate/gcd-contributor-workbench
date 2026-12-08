import { useState } from "react";
import type {
  AuditSnapshotHistoryPoint,
  FieldGapMetric,
  GapCategory,
} from "../types/gcd";

interface CompletenessDonutChartProps {
  complete: number;
  partial: number;
  skeleton: number;
  overallPct: number;
  labels?: {
    complete: string;
    partial: string;
    skeleton: string;
    centerCaption: string;
  };
}

export function CompletenessDonutChart({
  complete,
  partial,
  skeleton,
  overallPct,
  labels = {
    complete: "Complete",
    partial: "Partial",
    skeleton: "Skeleton",
    centerCaption: "Complete",
  },
}: CompletenessDonutChartProps) {
  const total = Math.max(complete + partial + skeleton, 1);
  const radius = 58;
  const circumference = 2 * Math.PI * radius;

  const completeLen = (complete / total) * circumference;
  const partialLen = (partial / total) * circumference;
  const skeletonLen = (skeleton / total) * circumference;

  const segments = [
    {
      label: labels.complete,
      count: complete,
      pct: (complete / total) * 100,
      color: "#059669",
      dotClass: "bg-emerald-600",
      length: completeLen,
      offset: 0,
    },
    {
      label: labels.partial,
      count: partial,
      pct: (partial / total) * 100,
      color: "#d97706",
      dotClass: "bg-amber-600",
      length: partialLen,
      offset: -completeLen,
    },
    {
      label: labels.skeleton,
      count: skeleton,
      pct: (skeleton / total) * 100,
      color: "#e11d48",
      dotClass: "bg-rose-600",
      length: skeletonLen,
      offset: -(completeLen + partialLen),
    },
  ];

  return (
    <div className="flex flex-col items-center gap-5 sm:flex-row sm:items-center">
      <div className="relative h-44 w-44 shrink-0">
        <svg
          viewBox="0 0 160 160"
          className="h-full w-full -rotate-90"
          role="img"
          aria-label={`Overall completeness ${overallPct.toFixed(1)} percent`}
        >
          <circle
            cx="80"
            cy="80"
            r={radius}
            fill="none"
            stroke="#e2e8f0"
            strokeWidth="18"
          />
          {segments.map((seg) => (
            <circle
              key={seg.label}
              cx="80"
              cy="80"
              r={radius}
              fill="none"
              stroke={seg.color}
              strokeWidth="18"
              strokeDasharray={`${seg.length} ${circumference}`}
              strokeDashoffset={seg.offset}
              strokeLinecap="butt"
            />
          ))}
        </svg>
        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
          <span className="text-2xl font-bold tracking-tight text-slate-900 tabular-nums">
            {overallPct.toFixed(1)}%
          </span>
          <span className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
            {labels.centerCaption}
          </span>
        </div>
      </div>

      <div className="w-full space-y-2.5">
        {segments.map((seg) => (
          <div
            key={seg.label}
            className="flex items-center justify-between rounded-lg bg-slate-50 px-3 py-2 text-sm"
          >
            <div className="flex items-center gap-2">
              <span className={`h-2.5 w-2.5 rounded-full ${seg.dotClass}`} />
              <span className="font-medium text-slate-700">{seg.label}</span>
            </div>
            <div className="text-right tabular-nums">
              <span className="font-semibold text-slate-900">
                {seg.count.toLocaleString()}
              </span>
              <span className="ml-2 text-xs text-slate-500">
                ({seg.pct.toFixed(1)}%)
              </span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

interface SnapshotTrendChartProps {
  history: AuditSnapshotHistoryPoint[];
}

export function SnapshotTrendChart({ history }: SnapshotTrendChartProps) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  if (history.length === 0) {
    return (
      <div className="flex h-44 items-center justify-center rounded-lg border border-dashed border-slate-200 text-sm text-slate-500">
        No audit history snapshots recorded yet.
      </div>
    );
  }

  const width = 460;
  const height = 180;
  const padLeft = 40;
  const padRight = 16;
  const padTop = 18;
  const padBottom = 30;
  const innerW = width - padLeft - padRight;
  const innerH = height - padTop - padBottom;

  const values = history.map((h) => h.overall_completeness_pct);
  const minVal = Math.max(0, Math.floor(Math.min(...values) - 3));
  const maxVal = Math.min(100, Math.ceil(Math.max(...values) + 3));
  const range = Math.max(maxVal - minVal, 1);

  const coords = history.map((pt, idx) => {
    const x =
      history.length === 1
        ? padLeft + innerW / 2
        : padLeft + (idx / (history.length - 1)) * innerW;
    const y =
      padTop +
      innerH -
      ((pt.overall_completeness_pct - minVal) / range) * innerH;
    return { x, y, pt };
  });

  const linePath = coords
    .map((c, idx) => `${idx === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`)
    .join(" ");

  const areaPath = `${linePath} L${coords[coords.length - 1].x.toFixed(1)},${(
    padTop + innerH
  ).toFixed(1)} L${coords[0].x.toFixed(1)},${(padTop + innerH).toFixed(1)} Z`;

  const yTicks = [minVal, Math.round((minVal + maxVal) / 2), maxVal];
  const activePoint =
    hoveredIdx !== null && coords[hoveredIdx]
      ? coords[hoveredIdx]
      : coords[coords.length - 1];

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-xs text-slate-500">
        <span>
          Snapshot:{" "}
          <strong className="text-slate-700">
            {activePoint.pt.dump_date ?? activePoint.pt.snapshot_id}
          </strong>
        </span>
        <span className="tabular-nums">
          Completeness:{" "}
          <strong className="text-slate-900">
            {activePoint.pt.overall_completeness_pct.toFixed(1)}%
          </strong>{" "}
          ({activePoint.pt.complete_issues.toLocaleString()} /{" "}
          {activePoint.pt.total_issues.toLocaleString()})
        </span>
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-44 w-full overflow-visible"
        role="img"
        aria-label="Completeness trend across dump snapshots"
      >
        <defs>
          <linearGradient id="gcdTrendFill" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor="#0f172a" stopOpacity="0.18" />
            <stop offset="100%" stopColor="#0f172a" stopOpacity="0.01" />
          </linearGradient>
        </defs>

        {yTicks.map((tick) => {
          const y = padTop + innerH - ((tick - minVal) / range) * innerH;
          return (
            <g key={tick}>
              <line
                x1={padLeft}
                x2={width - padRight}
                y1={y}
                y2={y}
                stroke="#e2e8f0"
                strokeDasharray="3 3"
              />
              <text
                x={padLeft - 6}
                y={y + 4}
                textAnchor="end"
                className="fill-slate-400 text-[10px] tabular-nums"
              >
                {tick}%
              </text>
            </g>
          );
        })}

        <path d={areaPath} fill="url(#gcdTrendFill)" />
        <path
          d={linePath}
          fill="none"
          stroke="#0f172a"
          strokeWidth="2.5"
          strokeLinejoin="round"
          strokeLinecap="round"
        />

        {coords.map((c, idx) => {
          const isHovered = hoveredIdx === idx;
          const label = (c.pt.dump_date ?? c.pt.snapshot_id).slice(0, 7);
          return (
            <g
              key={c.pt.snapshot_id}
              onMouseEnter={() => setHoveredIdx(idx)}
              onMouseLeave={() => setHoveredIdx(null)}
              className="cursor-pointer"
            >
              <circle
                cx={c.x}
                cy={c.y}
                r={isHovered ? 6 : 4}
                fill={isHovered ? "#f59e0b" : "#0f172a"}
                stroke="#ffffff"
                strokeWidth="2"
              />
              <text
                x={c.x}
                y={height - 8}
                textAnchor="middle"
                className="fill-slate-500 text-[10px] tabular-nums"
              >
                {label}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

interface MissingFieldBarChartProps {
  gaps: FieldGapMetric[];
  selectedCategory?: GapCategory | "";
  onSelectCategory?: (category: GapCategory | "") => void;
}

export function MissingFieldBarChart({
  gaps,
  selectedCategory = "",
  onSelectCategory,
}: MissingFieldBarChartProps) {
  if (gaps.length === 0) {
    return (
      <div className="py-6 text-center text-sm text-slate-500">
        No field gap metrics available.
      </div>
    );
  }

  return (
    <div className="space-y-2.5">
      {gaps.map((gap) => {
        const isSelected = selectedCategory === gap.category;
        const pct = Math.min(100, Math.max(0, gap.missing_pct));
        return (
          <button
            key={gap.category}
            type="button"
            onClick={() =>
              onSelectCategory?.(isSelected ? "" : gap.category)
            }
            className={`block w-full rounded-lg border p-2.5 text-left transition ${
              isSelected
                ? "border-amber-500 bg-amber-50/70 ring-1 ring-amber-400"
                : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50"
            }`}
          >
            <div className="flex items-center justify-between gap-2 text-xs">
              <span className="font-medium text-slate-800">{gap.label}</span>
              <span className="shrink-0 font-semibold text-slate-900 tabular-nums">
                {gap.missing_count.toLocaleString()} ({pct.toFixed(1)}%)
              </span>
            </div>
            <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-slate-100">
              <div
                className={`h-full rounded-full transition-all ${
                  pct >= 25
                    ? "bg-rose-500"
                    : pct >= 15
                      ? "bg-amber-500"
                      : "bg-slate-700"
                }`}
                style={{ width: `${pct}%` }}
              />
            </div>
          </button>
        );
      })}
    </div>
  );
}

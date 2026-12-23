import { useId } from "react";
import { HelpCircle } from "lucide-react";

interface TermTooltipProps {
  term: string;
  description: string;
  align?: "left" | "center" | "right";
}

const ALIGN_CLASS: Record<NonNullable<TermTooltipProps["align"]>, string> = {
  left: "left-0",
  center: "left-1/2 -translate-x-1/2",
  right: "right-0",
};

export function TermTooltip({
  term,
  description,
  align = "center",
}: TermTooltipProps) {
  const tooltipId = useId();

  return (
    <span className="group relative inline-flex items-center align-middle">
      <button
        type="button"
        aria-label={`${term} 설명`}
        aria-describedby={tooltipId}
        onClick={(e) => e.stopPropagation()}
        className="inline-flex h-4 w-4 items-center justify-center rounded-full text-slate-400 transition-colors hover:text-cyan-300 focus:outline-none focus-visible:text-cyan-300 focus-visible:ring-1 focus-visible:ring-cyan-400"
      >
        <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      <span
        id={tooltipId}
        role="tooltip"
        aria-label={`${term} 설명`}
        className={`pointer-events-none invisible absolute top-full z-50 mt-1.5 w-60 rounded-lg border border-cyan-500/40 bg-slate-950/95 p-2.5 text-left font-sans text-[11px] font-normal leading-relaxed whitespace-normal text-slate-200 opacity-0 shadow-xl transition-opacity duration-150 group-hover:visible group-hover:opacity-100 group-focus-within:visible group-focus-within:opacity-100 ${ALIGN_CLASS[align]}`}
      >
        <span className="mb-0.5 block font-semibold text-cyan-300">{term}</span>
        {description}
      </span>
    </span>
  );
}

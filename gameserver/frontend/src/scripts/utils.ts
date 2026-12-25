import { ReactNode, useEffect, useRef, useState } from "react";
import { create } from "zustand";

// In this order the first lines of a chart are the easiest to tell apart.
const SERIES_COLORS = [
    "blue", "orange", "green", "red", "violet", "cyan", "yellow", "pink", "teal", "grape", "lime", "indigo",
];
const SERIES_SHADES = [6, 3, 8];

/** The color of the n-th line of a chart: the first 36 are all different. */
export const seriesColor = (n: number) => {
    const shade = SERIES_SHADES[Math.floor(n / SERIES_COLORS.length) % SERIES_SHADES.length];
    return `${SERIES_COLORS[n % SERIES_COLORS.length]}.${shade}`;
};

/** The severities an announcement can have. */
export const SEVERITY_COLORS: Record<string, string> = {
    info: "blue",
    warning: "yellow",
    critical: "red",
};

type Ranked = { score: number; team: string };
export const scoreBoardSortFunction = (a: Ranked, b: Ranked) =>
    b.score - a.score || a.team.localeCompare(b.team);

/** The interval selected on a chart, or all of it once that no longer fits. */
export const useBrushRange = (dataLength: number) => {
    const [range, setRange] = useState<{ startIndex: number; endIndex: number }>();
    const last = Math.max(dataLength - 1, 0);
    const valid = range && range.endIndex <= last;
    return {
        startIndex: valid ? range.startIndex : 0,
        endIndex: valid ? range.endIndex : last,
        onChange: setRange,
    };
};

/** The vertical range of a chart, with some air around the values. */
export const chartDomain = (values: number[]): [number, number] => {
    if (values.length === 0) return [0, 0];
    const min = values.reduce((a, b) => Math.min(a, b));
    const max = values.reduce((a, b) => Math.max(a, b), 0);
    return [Math.max(Math.round(min * 0.95), 0), Math.round(max * 1.05)];
};

type GlobalState = {
    headerComponents: ReactNode;
    setHeaderComponents: (components: ReactNode) => void;
    loading: boolean;
    setLoading: (loading: boolean) => void;
};

export const useGlobalState = create<GlobalState>()((set) => ({
    headerComponents: null,
    setHeaderComponents: (headerComponents) => set({ headerComponents }),
    loading: false,
    setLoading: (loading) => set({ loading }),
}));

/** Covers the page with the loading overlay for as long as `loading` holds. */
export const usePageLoading = (loading: boolean) => {
    const setLoading = useGlobalState((state) => state.setLoading);
    useEffect(() => {
        setLoading(loading);
        return () => setLoading(false);
    }, [loading, setLoading]);
};

/**
 * Keeps the header of a table in view while the page scrolls past it.
 *
 * `position: sticky` cannot do it here: the table lives in an area that scrolls
 * sideways, and that area is what the header would stick to.
 */
export const useStickyHeader = (headHeight: number, topOffset: number) => {
    const tableRef = useRef<HTMLTableElement>(null);

    useEffect(() => {
        let frame = 0;
        // The cells whose width is pinned: none while the header is in place.
        let pinned: HTMLElement[] = [];

        const place = (measure: boolean) => {
            const table = tableRef.current;
            const head = table?.tHead;
            if (!table || !head) return;

            const release = () => {
                table.style.marginTop = "";
                Object.assign(head.style, { position: "", top: "", left: "", width: "", zIndex: "" });
                for (const cell of pinned) cell.style.minWidth = "";
                pinned = [];
            };
            if (measure) release();

            const box = table.getBoundingClientRect();
            if (box.top - (pinned.length ? headHeight : 0) >= topOffset) {
                if (pinned.length) release();
                return;
            }
            if (!pinned.length) {
                // Out of the flow the header no longer shares its columns with
                // the body: both keep the widths they have together.
                pinned = [head.rows[0], table.tBodies[0]?.rows[0]].flatMap((row) => [...(row?.cells ?? [])]);
                const widths = pinned.map((cell) => cell.getBoundingClientRect().width);
                pinned.forEach((cell, i) => (cell.style.minWidth = `${widths[i]}px`));
                table.style.marginTop = `${headHeight}px`;
            }
            Object.assign(head.style, {
                position: "fixed",
                top: `${topOffset}px`,
                left: `${box.left}px`,
                width: `${box.width}px`,
                zIndex: "100",
            });
        };

        const schedule = (measure: boolean) => {
            cancelAnimationFrame(frame);
            frame = requestAnimationFrame(() => place(measure));
        };
        const onScroll = () => schedule(false);
        const onResize = () => schedule(true);

        // Captured, so that the sideways scroll of the area counts too.
        document.addEventListener("scroll", onScroll, { capture: true, passive: true });
        window.addEventListener("resize", onResize);
        return () => {
            document.removeEventListener("scroll", onScroll, { capture: true });
            window.removeEventListener("resize", onResize);
            cancelAnimationFrame(frame);
        };
    }, [headHeight, topOffset]);

    return tableRef;
};

import type { ChartType, ScriptableContext } from "chart.js";

/** Common tension to use for all bar charts */
export const CHART_JS_LINE_TENSION = 0.3;

/** Points start at their final x and rise from the bottom of the plot area. */
export function riseChartFromBottom<T extends ChartType>() {
    return {
        x: { duration: 0 },
        y: {
            from: (ctx: ScriptableContext<T>) =>
                ctx.type === 'data' && ctx.mode === 'default' ? ctx.chart.chartArea.bottom : 0,
        },
    };
}

/** Draws the chart when its tab is first opened, or right away if it isn't in a tab. */
export function showChartWhenVisible(canvas: HTMLCanvasElement, draw: () => void): void {
    const pane = canvas.closest('.tab-pane');
    if (!pane) return draw();

    new IntersectionObserver(([entry], observer) => {
        if (entry?.isIntersecting) {
            observer.disconnect();
            draw();
        }
    }).observe(pane);
}
import { Chart, type Plugin } from 'chart.js/auto';
import { interpolateRainbow, interpolateRdYlGn, schemeTableau10 } from 'd3-scale-chromatic';

/**
 * Distinct colors for categories (scales, exams, sections, answers): the Tableau 10 palette,
 * then evenly spaced hues when there are more than ten.
 *
 * @param {number} count - The number of colors.
 * @return {string[]} The colors, as CSS colors.
 */
export function categoryColors(count: number): string[] {
    if (count <= schemeTableau10.length) return schemeTableau10.slice(0, count);
    return Array.from({ length: count }, (_, index) => interpolateRainbow(index / count));
}

/**
 * Colors from red (lowest) to green (highest), e.g. for an open question's quarters.
 *
 * @param {number} count - The number of colors.
 * @return {string[]} The colors, as CSS colors.
 */
export function redToGreenColors(count: number): string[] {
    return Array.from({ length: count }, (_, index) => interpolateRdYlGn(count > 1 ? index / (count - 1) : 1));
}
/**
 * A plugin writing each bar's value above it (bars of hidden datasets excepted).
 *
 * @param format - The text shown for a value; the value itself by default.
 * @return The plugin.
 */
export function barValueLabels(format: (value: unknown) => string = String): Plugin<'bar'> {
    return {
        id: 'barValueLabels',
        afterDatasetsDraw(chart) {
            const { ctx } = chart;
            ctx.save();
            ctx.font = `${Chart.defaults.font.size ?? 12}px ${Chart.defaults.font.family ?? 'sans-serif'}`;
            ctx.fillStyle = String(Chart.defaults.color);
            ctx.textAlign = 'center';
            ctx.textBaseline = 'bottom';

            chart.data.datasets.forEach((dataset, datasetIndex) => {
                if (!chart.isDatasetVisible(datasetIndex)) return;
                chart.getDatasetMeta(datasetIndex).data.forEach((bar, index) => {
                    ctx.fillText(format(dataset.data[index]), bar.x, bar.y - 5);
                });
            });
            ctx.restore();
        },
    };
}

/**
 * The canvas a chart is drawn on.
 *
 * @param {string} id - The canvas's id.
 * @return {HTMLCanvasElement | null} The canvas, or null if the page doesn't show this chart.
 */
export function chartCanvas(id: string): HTMLCanvasElement | null {
    const element = document.getElementById(id);
    return element instanceof HTMLCanvasElement ? element : null;
}

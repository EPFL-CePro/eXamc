import { Chart } from 'chart.js/auto';

import type { ComVsIndChart, CorrelationChart, GradesLineChart } from './types.ts';
import { barValueLabels, categoryColors, chartCanvas } from '../charts.ts';

/** Writes each bar's value (an average grade) above it. */
const valueLabels = barValueLabels();

/**
 * Line chart of a grades distribution: one line per scale, exam or section, In distinct colors.
 * It fills its container (which sets its height) rather than keeping an aspect ratio.
 * Nothing is drawn if the page doesn't show this chart.
 *
 * @param {GradesLineChart} data - The lines.
 * @param {(number | string)[]} grades - The grades (x axis).
 */
export function createGradesLineChart({ canvasId, yLabel, datasets }: GradesLineChart, grades: (number | string)[]): void {
    const canvas = chartCanvas(canvasId);
    if (!canvas) return;

    const colors = categoryColors(datasets.length);
    new Chart(canvas, {
        type: 'line',
        data: {
            labels: grades,
            datasets: datasets.map((dataset, index) => ({
                ...dataset,
                fill: false,
                backgroundColor: colors[index] ?? '#999',
                borderColor: colors[index] ?? '#999',
            })),
        },
        options: {
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: { title: { display: true, text: 'Grades distribution' } },
            scales: {
                x: { title: { display: true, text: 'Grades' } },
                y: { title: { display: true, text: yLabel } },
            },
        },
    });
}

/**
 * Bar chart of the average grade of the global, common and individual parts, per exam or
 * section, each bar's value written above it. Nothing is drawn if the page doesn't show this chart.
 *
 * @param {ComVsIndChart} data - The averages.
 */
export function createComVsIndChart({ canvasId, labels, global, common, individual }: ComVsIndChart): void {
    const canvas = chartCanvas(canvasId);
    if (!canvas) return;

    const colors = categoryColors(3);
    new Chart(canvas, {
        type: 'bar',
        data: {
            labels,
            datasets: [
                { label: 'Global', data: global, backgroundColor: colors[0] ?? '#999' },
                { label: 'Common', data: common, backgroundColor: colors[1] ?? '#999' },
                { label: 'Individual', data: individual, backgroundColor: colors[2] ?? '#999' },
            ],
        },
        options: {
            aspectRatio: 3, // as wide as the page, not too tall
            scales: { y: { min: 1, max: 6 } },
        },
        plugins: [valueLabels],
    });
}

/**
 * Scatter plot of each student's common points against their individual points, filling its
 * container (the table cell sets its size). Nothing is drawn if the page doesn't show this chart.
 *
 * @param {CorrelationChart} data - The students' points.
 */
export function createCorrelationChart({ canvasId, points }: CorrelationChart): void {
    const canvas = chartCanvas(canvasId);
    if (!canvas) return;

    new Chart(canvas, {
        type: 'scatter',
        data: {
            datasets: [{
                label: 'Common vs individual, by student',
                data: points,
                backgroundColor: categoryColors(1)[0] ?? '#999',
            }],
        },
        options: {
            maintainAspectRatio: false,
            plugins: { legend: { display: false } }, // the column header says what the chart shows
            scales: {
                x: { title: { display: true, text: 'Common' } },
                y: { title: { display: true, text: 'Individual' } },
            },
        },
    });
}
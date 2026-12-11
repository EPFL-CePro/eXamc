import { Chart } from 'chart.js/auto';

import type { ByExamChart, McqChart as ClosedEndedChart, OpenChart } from './types.ts';
import { barValueLabels, categoryColors, redToGreenColors } from '../charts.ts';
import { showChartWhenVisible } from '@examc/helpers/charts.ts';

/** Writes each bar's value, as a percentage, above it. */
const percentLabels = barValueLabels((value) => `${String(value)} %`);


/**
 * Bar chart of a multiple-choice question's answers: share of students per answer,
 * with the number of students in the tooltip.
 *
 * @param {ClosedEndedChart} data - The question's answers.
 */
export function createClosedEndedChart({ canvasId, labels, rates, quantities }: ClosedEndedChart): void {
    const canvas = document.querySelector<HTMLCanvasElement>(`#${canvasId}`);
    if (!canvas) return;

    showChartWhenVisible(canvas, () => new Chart(canvas, {
        type: 'bar',
        data: {
            labels,
            datasets: [
                { label: 'Quantity',
                    data: rates,
                    backgroundColor: categoryColors(labels.length)
                }
            ]
        },
        options: {
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: (item) => `${item.parsed.y} %`,
                        footer: (items) => `Qty : ${quantities[items[0]?.dataIndex ?? 0] ?? ''}`,
                    },
                },
            },
            scales: {
                x: { grid: { display: false } },
                y: { display: false, max: 120 }, // room for the labels above the bars
            },
        },
        plugins: [percentLabels],
    }));
}

/**
 * Stacked horizontal bar of an open question's points: students per quarter of the max points,
 * from red (lowest quarter) to green.
 *
 * @param {OpenChart} data - The question's quarters.
 * @param {number} presentStudents - The number of students present (the bar's full length).
 */
export function createOpenChart({ canvasId, quarters }: OpenChart, presentStudents: number): void {
    const canvas = document.querySelector<HTMLCanvasElement>(`#${canvasId}`);
    if (!canvas) return;

    const colors = redToGreenColors(4);
    showChartWhenVisible(canvas, () => new Chart(canvas, {
        type: 'bar',
        data: {
            labels: [''],
            datasets: quarters.map((quarter, index) => ({
                label: `<= ${quarter.maxPoints} points`,
                data: [quarter.students],
                backgroundColor: colors[index] ?? '#999',
            })),
        },
        options: {
            maintainAspectRatio: false,
            indexAxis: 'y',
            plugins: { title: { display: true, text: 'Students Points' } },
            scales: {
                x: { stacked: true, max: presentStudents },
                y: { stacked: true },
            },
        },
    }));
}

/**
 * Bar chart of a common question's answers in one of the common exams.
 *
 * @param {ByExamChart} data - The exam's answers to the question.
 */
export function createByExamChart({ canvasId, labels, percents, students }: ByExamChart): void {
    const canvas = document.querySelector<HTMLCanvasElement>(`#${canvasId}`);
    if (!canvas) return;

    showChartWhenVisible(canvas, () => new Chart(canvas, {
        type: 'bar',
        data: {
            labels,
            datasets: [
                {
                    label: 'percent',
                    data: percents,
                    backgroundColor: categoryColors(labels.length)
                }
            ],
        },
        options: {
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        title: (items) => items[0]?.label === 'NA' ? 'NA: no answer, or several boxes ticked' : items[0]?.label ?? '',
                        label: (item) => `${item.parsed.y} %`,
                        footer: (items) => `Students: ${students[items[0]?.dataIndex ?? 0] ?? ''}`,
                    },
                },
            },
            scales: {
                x: { grid: { display: false } },
                y: { display: false, max: 120 }, // room for the labels above the bars
            },
        },
        plugins: [percentLabels],
    }));
}

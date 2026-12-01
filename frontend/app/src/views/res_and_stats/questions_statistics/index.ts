import 'datatables.net-bs5/css';
import '../charts.scss';

import { setupDatatables } from '@examc/helpers/datatables.ts';
import { byId } from '@examc/helpers/dom.ts';
import { parseJson } from '@examc/helpers/http.ts';

import { createByExamChart, createClosedEndedChart, createOpenChart } from './charts.ts';
import type { QuestionsStatsCharts } from './types.ts';
import { initPdfDownloads } from '@examc/helpers/pdf.ts';
import { manageTabs } from '@examc/helpers/tabs.ts';
import { createStatsTable } from '../helpers.ts';


/**
 * "Show in pdf" links open the catalog in the dialog, searched for the question's code.
 *
 * @param {HTMLElement} modal - The dialog.
 * @param {string} catalogUrl - The catalog PDF's URL.
 */
function initCatalogDialog(modal: HTMLElement, catalogUrl: string): void {
    const viewer = modal.querySelector<HTMLElement>('[data-pdf-viewer]');
    modal.addEventListener('show.bs.modal', (event) => {
        const trigger = (event as Event & { relatedTarget?: HTMLElement }).relatedTarget;
        const code = trigger?.dataset['questionCode'] ?? '';

        const embed = document.createElement('embed');
        embed.type = 'application/pdf';
        embed.src = `${catalogUrl}#search=${encodeURIComponent(code)}&toolbar=0&navpanes=0&scrollbar=0`;
        embed.className = 'flex-grow-1 w-100';
        viewer?.replaceChildren(embed);
    });
}

document.addEventListener('DOMContentLoaded', () => {
    // Not rendered when the user isn't allowed or there is no statistic.
    const root = byId('questions-statistics');

    manageTabs({ tabListSelector: "#questions-stats-tabs" });

    // Charts
    const charts = parseJson<QuestionsStatsCharts>(byId('questions-stats-charts').textContent);
    if (charts) {
        charts.mcq.forEach(createClosedEndedChart);
        charts.open.forEach((chart) => createOpenChart(chart, charts.presentStudents));
        charts.byExam.forEach(createByExamChart);
    }

    manageTabs({ tabListSelector: '#questions-statistics-pills-tab' });

    // Tables, measured again once their section or tab is shown (they may be created hidden)
    setupDatatables();

    const tables = Array.from(root.querySelectorAll<HTMLTableElement>('table[data-stats-table]'))
        .map((table) => createStatsTable({ table }));

    tables.forEach((table) => table.columns.adjust());

    initPdfDownloads();

    // doesn't use requireData, as it is not guaranteed that the project is imported yet.
    const catalogUrl = root.dataset["catalogUrl"];
    if (catalogUrl) initCatalogDialog(byId('display-pdf-modal'), catalogUrl);
});
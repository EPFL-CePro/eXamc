import 'datatables.net-bs5/css';
import '../charts.scss';

import { manageTabs } from "@examc/helpers/tabs";
import { initPdfDownloads } from '@examc/helpers/pdf.ts';
import { setupDatatables } from "@examc/helpers/datatables.ts";
import { parseJson } from '@examc/helpers/http.ts';
import { createStatsTable, initStatsToggles } from '../helpers.ts';
import { createComVsIndChart, createCorrelationChart, createGradesLineChart } from './charts.ts';
import type { GeneralStatsCharts } from './types.ts';

document.addEventListener("DOMContentLoaded", () => {
    // A common exam's page has tabs; a single exam's page doesn't.
    const root = document.getElementById('general-stats-tab-content') ?? document.body;

    manageTabs({
        tabListSelector: "#general-stats-tabs",
        additionalTabs: [
            {
                tabListSelectors: ["#stats-by-exam-tabs", "#stats-by-section-tabs", "#stats-com-vs-ind-tabs"],
                tabKey: "scale"
            },
            {
                tabListSelectors: ["#stats-com-vs-ind-tab-content" ],
                tabKey: "by"
            }
        ]
     });

    // Charts (not rendered when the user isn't allowed)
    const chartsData = document.getElementById('general-stats-charts')?.textContent;
    const charts = chartsData ? parseJson<GeneralStatsCharts>(chartsData) : null;
    if (charts) {
        charts.lines.forEach((chart) => createGradesLineChart(chart, charts.grades));
        charts.comVsInd.forEach(createComVsIndChart);
        charts.correlation.forEach(createCorrelationChart);
    }

    initPdfDownloads();

    // Tables, measured again once their section or tab is shown (they may be created hidden)
    setupDatatables();

    const tables = Array.from(root.querySelectorAll<HTMLTableElement>('table[data-stats-table]'))
        .map((table) => createStatsTable({ table }));
    tables.forEach((table) => table.columns.adjust());
    initStatsToggles(root, tables);
});

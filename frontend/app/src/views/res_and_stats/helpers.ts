import DataTable, { type Api } from 'datatables.net-bs5';

/**
 * Creates a statistics table: all rows on one page, no search box, no row count.
 * @param options.table - The table.
 * @return The DataTable.
 */
export function createStatsTable(options: { table: HTMLTableElement }): Api<unknown> {
    const { table } = options;

    return new DataTable(table, {
        paging: false,
        searching: false,
        autoWidth: false,
        scrollX: true,
        info: false,
        order: [[0, 'asc']]
    });
}

/**
 * A switch controlling a statistics table (aria-controls: the table's id) shows or hides its
 * columns whose header has data-stats-toggle: checked shows them.
 *
 * @param root - The element holding the switches.
 * @param tables - The statistics tables.
 */
export function initStatsToggles(root: HTMLElement, tables: Api<unknown>[]): void {
    const apply = (input: HTMLInputElement): void => {
        const tableId = input.getAttribute('aria-controls');
        if (!tableId) return;

        const tableEl = document.getElementById(tableId);
        tables.find((table) => table.table().node() === tableEl)
            ?.columns('[data-stats-toggle]').visible(input.checked);
    };

    // On refresh, the browser restores the switches without a change event: apply their state now.
    root.querySelectorAll<HTMLInputElement>('input[aria-controls]:not(:checked)').forEach(apply);

    root.addEventListener('change', (event) => {
        if (event.target instanceof HTMLInputElement) apply(event.target);
    });
}
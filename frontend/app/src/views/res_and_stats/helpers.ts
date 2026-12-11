import DataTable, { type Api } from 'datatables.net-bs5';

/**
 * Creates a statistics table: all rows on one page, no search box, no row count. It's measured again each time a
 * tab or a collapsed section is shown while it's visible: created hidden, its columns are measured 0 wide, and its
 * header (a separate table, with scrollX) stays squeezed to the left.
 * @param options.table - The table.
 * @return The DataTable.
 */
export function createStatsTable(options: { table: HTMLTableElement }): Api<unknown> {
    const { table } = options;

    const dataTable = new DataTable(table, {
        paging: false,
        searching: false,
        scrollX: true,
        info: false,
        order: [[0, 'asc']]
    });

    const adjustIfVisible = (): void => {
        // offsetParent is null while the table, or one of its parents, is hidden
        if (table.offsetParent !== null) dataTable.columns.adjust();
    };
    document.addEventListener('shown.bs.tab', adjustIfVisible);
    document.addEventListener('shown.bs.collapse', adjustIfVisible);

    return dataTable;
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
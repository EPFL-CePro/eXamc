
/**
 * Creates a statistics table: all rows, no search, sorted by question.
 *
 * @param {HTMLTableElement} table - The table.
 * @return {Api<unknown>} The DataTable.
 */
function createStatsTable(table: HTMLTableElement): Api<unknown> {
    return new DataTable(table, {
        scrollY: '68vh',
        paging: false,
        searching: false,
        info: false,
        order: [[1, 'asc']]
    });
}
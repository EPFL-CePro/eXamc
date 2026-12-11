import { byId } from '@examc/helpers/dom.ts';
import * as api from './api';
import { entries, entryIndexOf, type GroupEntry } from './config';
import { onPageLoaded } from './events';
import { follow } from './pages-list';
import { state } from './state';
import { showPage } from './viewer/page-view';

/**
 * Moving between pages: the review group's pages (in the table's order), a copy's other pages,
 * the same student in other questions; and the page indicator of the bottom bar.
 */

const previousPageButton = byId<HTMLButtonElement>('btn-previous-page');
const nextPageButton = byId<HTMLButtonElement>('btn-next-page');
const pageToggle = byId<HTMLButtonElement>('btn-page-select');
const pageMenu = byId<HTMLUListElement>('page-select-menu');

/**
 * The group page last asked for. Moving by offset starts from it, not from the page shown,
 * so pressing → twice quickly moves two pages even though the first one is still loading.
 */
let requestedIndex = 0;

/** Each navigation gets a number: a newer one stops an older one that is still trying pages. */
let latestNavigation = 0;

/** Page numbers are shown without leading zeros ("Copy 2, page 12"), like in the table. */
function label(copyNo: string | number, pageNo: string | number): string {
    return `Copy ${Number(copyNo)}, page ${Number(pageNo)}`;
}

/** Keeps the URL on the page shown, so reloading reopens it. */
function updateUrl(index: number): void {
    const url = new URL(window.location.href);
    url.searchParams.set('pageId', String(index + 1));
    url.searchParams.delete('copyNo');  // one-shot: pageId takes over once the copy is resolved
    history.replaceState(history.state, '', url);
}

/**
 * Copy and page numbers, without leading zeros: "0001" and "1" are the same copy. AMC copy numbers
 * aren't always numbers (they can be a student's name), so other values are only trimmed.
 */
function numberKey(value: string | number): string {
    const text = String(value).trim();
    return /^\d+$/.test(text) ? text.replace(/^0+(?=\d)/, '') : text;
}

/** The group's copies in the table's order (first row of each), with the indexes of their pages. */
const copyPages = new Map<string, number[]>();
entries.forEach((entry, index) => {
    const key = numberKey(entry.copyNo);
    const indexes = copyPages.get(key);
    if (indexes) indexes.push(index);
    else copyPages.set(key, [index]);
});
const copyOrder = [...copyPages.keys()];

/**
 * Shows the first of the group's pages at `candidates` (indexes, in order) that can be shown. A copy another
 * reviewer has open, or a missing page, is skipped. If none can be shown, the page shown doesn't change.
 */
async function showFirstAvailable(candidates: number[]): Promise<void> {
    const navigation = ++latestNavigation;
    const previous = requestedIndex;

    for (const target of candidates) {
        const entry = entries[target];
        if (!entry) continue;
        requestedIndex = target;
        const result = await showPage(String(entry.copyNo), String(entry.pageNo));

        if (navigation !== latestNavigation || result === 'superseded') return;
        if (result === 'shown') {
            updateUrl(target);
            return;
        }
        if (result === 'failed') break;
    }
    // Nothing shown: moving by offset starts from the page still shown
    requestedIndex = previous;
}

/**
 * Shows the review group's page at `index` (0-based, clamped). A copy another reviewer has open
 * (or a missing page) is skipped: the following pages are tried instead, wrapping around, each once.
 */
export async function goToEntry(index: number): Promise<void> {
    const total = entries.length;
    if (!total) return;
    const first = Math.min(total - 1, Math.max(0, index));
    await showFirstAvailable(Array.from({length: total}, (_, offset) => (first + offset) % total));
}

/** The previous (-1) or next (1) page of the review group; nothing past the first or last one. */
export function goToPageOffset(offset: number): void {
    const target = requestedIndex + offset;
    if (target >= 0 && target < entries.length) void goToEntry(target);
}

/**
 * The previous (-1) or next (1) student, in the table's order: another copy, on the same page number as the
 * current one if that copy has it, else on its first page. A copy that can't be shown (another reviewer has it
 * open) is skipped, in the same direction; nothing past the first or last copy.
 */
export function goToStudentOffset(direction: -1 | 1): void {
    const current = entries[requestedIndex];
    if (!current) return;

    const pageKey = numberKey(current.pageNo);
    const candidates: number[] = [];
    const position = copyOrder.indexOf(numberKey(current.copyNo));
    const copies = direction === 1 ? copyOrder.slice(position + 1) : copyOrder.slice(0, position).reverse();
    for (const copy of copies) {
        const pages = copyPages.get(copy) ?? [];
        const samePage = pages.find((index) => numberKey(entries[index]?.pageNo ?? '') === pageKey);
        const target = samePage ?? pages[0];
        if (target !== undefined) candidates.push(target);
    }
    if (candidates.length) void showFirstAvailable(candidates);
}

/** Opens a page of the copy shown; a page outside the review group is prepared by the server first. */
async function openCopyPage(copyNo: string, pageNo: string): Promise<void> {
    const index = entryIndexOf(copyNo, pageNo);
    if (index !== -1) {
        await goToEntry(index);
        return;
    }

    const navigation = ++latestNavigation;
    await api.requestCopyPage(copyNo, pageNo);
    if (navigation === latestNavigation) await showPage(copyNo, pageNo);
}

/** Opens the same student's copy in another question (the server resolves it from ?copyNo=). */
export function goToQuestion(baseUrl: string | undefined): void {
    const url = (baseUrl ?? '').trim();
    if (!url || !state.copyNo) return;
    window.location.assign(`${url}?copyNo=${encodeURIComponent(state.copyNo)}`);
}

/** The page indicator and menu of the bottom bar, for the page just loaded. */
function renderPageControls(copyNo: string, pageNo: string, copyPages: GroupEntry[], inGroup: boolean): void {
    // The indicator: which copy and page; a warning when the page isn't part of this question
    pageToggle.replaceChildren();
    if (!inGroup) {
        const warning = document.createElement('i');
        warning.className = 'fa-solid fa-triangle-exclamation text-warning me-1';
        warning.setAttribute('aria-hidden', 'true');
        pageToggle.append(warning);
    }
    pageToggle.append(label(copyNo, pageNo));
    pageToggle.dataset['bsTitle'] = inGroup
        ? `Page ${state.entryIndex + 1} of ${entries.length} in this question`
        : 'This page isn\'t part of this question';

    // The menu: the copy's pages, the ones from other questions marked
    pageMenu.replaceChildren(...copyPages.map((page) => {
        const pageCopy = String(page.copyNo);
        const pageNumber = String(page.pageNo);
        const isCurrent = Number(pageNumber) === Number(pageNo);

        const item = document.createElement('a');
        item.href = '#';
        item.className = 'dropdown-item d-flex justify-content-between gap-3' + (isCurrent ? ' active' : '');
        if (isCurrent) item.setAttribute('aria-current', 'page');
        item.append(`Page ${Number(pageNumber)}`);
        if (entryIndexOf(pageCopy, pageNumber) === -1) {
            const note = document.createElement('small');
            note.className = isCurrent ? '' : 'text-body-secondary';
            note.textContent = 'other question';
            item.append(note);
        }
        item.addEventListener('click', (event) => {
            event.preventDefault();
            void openCopyPage(pageCopy, pageNumber);
        });

        const li = document.createElement('li');
        li.append(item);
        return li;
    }));

    previousPageButton.disabled = state.entryIndex <= 0;
    nextPageButton.disabled = state.entryIndex >= entries.length - 1;
}

/** Opens the page given by the URL (?pageId=, 1-based), or the first one. */
export function start(firstPage: number): void {
    void goToEntry(firstPage > 0 ? firstPage - 1 : 0);
}

export function init(): void {
    previousPageButton.addEventListener('click', () => goToPageOffset(-1));
    nextPageButton.addEventListener('click', () => goToPageOffset(1));

    // Long copies: open the page menu scrolled to the current page
    pageToggle.addEventListener('shown.bs.dropdown', () => {
        pageMenu.querySelector('.active')?.scrollIntoView({block: 'center'});
    });

    document.querySelectorAll<HTMLElement>('#btn-previous-question, #btn-next-question, .js-question-link').forEach((element) => {
        element.addEventListener('click', (event) => {
            event.preventDefault();
            goToQuestion(element.dataset['stepUrl']);
        });
    });

    onPageLoaded(({copyNo, pageNo, data, inGroup}) => {
        const copyPages: GroupEntry[] = data.copyPages ?? [];
        renderPageControls(copyNo, pageNo, copyPages ?? [], inGroup);
        follow(copyNo, pageNo);
    });
}
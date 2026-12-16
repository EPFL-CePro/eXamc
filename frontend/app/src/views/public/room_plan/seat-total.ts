import { seatTotal } from "./room-previews";

/**
 * Write the total number of seats of the plans in `list` into `element` (a tab's
 * "Seats available", next to its "Selected rooms" heading).
 */
export function showSeatTotal(element: HTMLElement | null, list: HTMLElement): void {
    if (!element) return;

    const value = element.querySelector<HTMLElement>("[data-total-seats-value]");
    const note = element.querySelector<HTMLElement>("[data-total-seats-note]");
    const { total, pending, unknown } = seatTotal(list);

    if (value) value.textContent = pending > 0 ? `${total}…` : String(total);
    if (note) {
        note.textContent = unknown > 0 ? `(${unknown} room${unknown === 1 ? "" : "s"} without a seat count)` : "";
    }
}
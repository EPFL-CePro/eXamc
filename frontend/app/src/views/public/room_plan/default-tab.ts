import type { SelectElement } from "@examc/components/select/index.ts";

import { initRoomPreviews, roomOrder } from "./room-previews";

export interface DefaultTabElements {
    /** The rooms: its value is the selected file names. */
    select: SelectElement;
    list: HTMLElement;
    form: HTMLFormElement;
    skippingInputs: HTMLInputElement[];
    numberingInputs: HTMLInputElement[];
    fillAllSeats: HTMLInputElement | null;
    specialFileRow: HTMLElement | null;
    lastSeatNumberRow: HTMLElement | null;
    /** "Room filling" (spread / fill in order). */
    roomFillingRow: HTMLElement | null;
    /** Hidden room_order field: the plans' order, sent with the form. */
    roomOrderInput: HTMLInputElement | null;
}

/** The order kept by the form after a POST re-render (a JSON list), or none. */
function parseOrder(raw: string | undefined): string[] {
    if (!raw) return [];
    try {
        const order: unknown = JSON.parse(raw);
        return Array.isArray(order) ? order.filter((value): value is string => typeof value === "string") : [];
    } catch {
        return [];
    }
}

/** Default tab: room previews (reorderable, with seat counts) + show/hide form rows depending on the options. */
export function initDefaultTab(
    el: DefaultTabElements,
    template: HTMLTemplateElement,
    mapUrl: string,
    infoUrl: string,
    /** Called when the rooms change (added, removed, moved, seat count arrived), e.g. to update the total. */
    onRoomsChange?: () => void,
): void {
    initRoomPreviews(el.select, el.list, template, mapUrl, {
        infoUrl,
        initialOrder: parseOrder(el.roomOrderInput?.value),
        onChange: () => {
            if (el.roomOrderInput) el.roomOrderInput.value = JSON.stringify(roomOrder(el.list));
            onRoomsChange?.();
        },
    });

    const checkedValue = (inputs: HTMLInputElement[]): string | undefined =>
        inputs.find((input) => input.checked)?.value;

    /** The special file is needed when skipping seats or using special numbering. */
    const showHideSpecialFile = (): void => {
        const show = checkedValue(el.skippingInputs) === "skip" || checkedValue(el.numberingInputs) === "special";
        el.specialFileRow?.classList.toggle("d-none", !show);
    };

    /** "Last seat number" is irrelevant when all seats are filled. */
    const showHideLastNumber = (): void => {
        el.lastSeatNumberRow?.classList.toggle("d-none", Boolean(el.fillAllSeats?.checked));
    };

    /**
     * "Room filling" only matters when a range of numbers is shared out between the rooms:
     * not when all seats are filled, and not with special numbering (see seat_ranges()).
     */
    const showHideRoomFilling = (): void => {
        // Same test as seat_ranges(): with "Skip", special numbering is not used
        const specialNumbering =
            checkedValue(el.numberingInputs) === "special" && checkedValue(el.skippingInputs) !== "skip";
        const hide = Boolean(el.fillAllSeats?.checked) || specialNumbering;
        el.roomFillingRow?.classList.toggle("d-none", hide);
    };

    // The rooms' change events reach the form too: not an input, ignored here (the previews follow them)
    el.form.addEventListener("change", (event) => {
        if (!(event.target instanceof HTMLInputElement)) return;

        if (el.skippingInputs.includes(event.target) || el.numberingInputs.includes(event.target)) {
            showHideSpecialFile();
            showHideRoomFilling();
        } else if (event.target === el.fillAllSeats) {
            showHideLastNumber();
            showHideRoomFilling();
        }
    });

    // Initial state (also correct after a POST re-render)
    showHideSpecialFile();
    showHideLastNumber();
    showHideRoomFilling();
}
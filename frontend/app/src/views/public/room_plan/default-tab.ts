import type { SelectElement } from "@examc/components/select/index.ts";

import { initRoomPreviews, roomOrder, seatTotal } from "./room-previews";

export interface DefaultTabElements {
    /** The rooms: its value is the selected file names. */
    select: SelectElement;
    list: HTMLElement;
    form: HTMLFormElement;
    numberingInputs: HTMLInputElement[];
    specialFileRow: HTMLElement | null;
    /** Hidden room_order field: the plans' order, sent with the form. */
    roomOrderInput: HTMLInputElement | null;
    /** First and last seat number: not used with special numbering. */
    seatNumberInputs: HTMLInputElement[];
    /** Their "Seats" row, hidden with special numbering. */
    seatNumberRow: HTMLElement | null;
    /** "Room filling": hidden with special numbering, whose ids say where each label goes. */
    roomFillingRow: HTMLElement | null;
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

/** Default tab: room previews (reorderable, with seat counts) + show/hide form rows depending on the numbering. */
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
            showLastSeatPlaceholder();
            onRoomsChange?.();
        },
    });

    const checkedValue = (inputs: HTMLInputElement[]): string | undefined =>
        inputs.find((input) => input.checked)?.value;

    /** Special numbering places the special file's labels on the seats of their ids. */
    const isSpecialNumbering = (): boolean => checkedValue(el.numberingInputs) === "special";

    /** The special file is only used by special numbering. */
    const showHideSpecialFile = (): void => {
        el.specialFileRow?.classList.toggle("d-none", !isSpecialNumbering());
    };

    /**
     * The file's ids say which seat gets each label: first and last seat number don't apply, so their
     * row is hidden, and they're disabled so they aren't sent nor put in the URL. Room filling doesn't
     * apply either: its row is only hidden (the field is required, and ignored by the server).
     */
    const showHideSeatNumbers = (): void => {
        const special = isSpecialNumbering();
        for (const input of el.seatNumberInputs) {
            input.disabled = special;
        }
        el.seatNumberRow?.classList.toggle("d-none", special);
        el.roomFillingRow?.classList.toggle("d-none", special);
    };

    // The rooms' change events reach the form too: not an input, ignored here (the previews follow them)
    el.form.addEventListener("change", (event) => {
        if (event.target instanceof HTMLInputElement && el.numberingInputs.includes(event.target)) {
            showHideSpecialFile();
            showHideSeatNumbers();
        }
    });

    /**
     * In gray in the empty "Last seat" input: the number it gives when left empty, the last seat of the
     * selected rooms (first seat + their seats - 1; the number of seats when starting at 1).
     * Nothing until every room's seat count has arrived, or without rooms.
     */
    function showLastSeatPlaceholder(): void {
        const first = el.seatNumberInputs.find((input) => input.name === "first_seat_number");
        const last = el.seatNumberInputs.find((input) => input.name === "last_seat_number");
        if (!last) return;

        const { total, pending } = seatTotal(el.list);
        const start = Number.parseInt(first?.value ?? "", 10);
        last.placeholder = total > 0 && pending === 0 ? String((Number.isNaN(start) ? 1 : start) + total - 1) : "";
    }

    el.seatNumberInputs
        .find((input) => input.name === "first_seat_number")
        ?.addEventListener("input", showLastSeatPlaceholder);

    // Initial state (also correct after a POST re-render)
    showHideSpecialFile();
    showHideSeatNumbers();
    showLastSeatPlaceholder();
}
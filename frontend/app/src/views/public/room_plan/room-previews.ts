import type { SelectElement } from "@examc/components/select";

export interface RoomPreviewOptions {
    /** Called once per room block, when it is created (e.g. to make the plan clickable). */
    onCreate?: ((block: HTMLElement, frame: HTMLElement, img: HTMLImageElement) => void) | undefined;
    /** Called after rooms were added, removed or moved, and when a room's seat count arrives. */
    onChange?: (() => void) | undefined;
    /** Order to restore (e.g. after a POST re-render): selected values, as the plans were shown. */
    initialOrder?: string[] | undefined;
    /** URL of a plan's metadata (JSON), "__file__" replaced by the room's name. Without it, no seat counts. */
    infoUrl?: string | undefined;
}

/** What the server says about a plan (get_room_plan_info). */
export interface RoomInfo {
    room: string;
    csv_file: string | null;
    /** Null when the room has no seat list. */
    seats: number | null;
}

export interface SeatTotal {
    /** Seats of the rooms whose count is known. */
    total: number;
    /** Rooms whose count hasn't arrived yet. */
    pending: number;
    /** Rooms without a seat count (no seat list, or the request failed). */
    unknown: number;
}

/** "CO_1.jpg" / "CO_1.csv" -> "CO_1" */
function roomName(fileName: string): string {
    return fileName.replace(/\.[^.]+$/, "");
}

/** A room as people write it: "CO_1" -> "CO 1" (like room_label() on the server). */
export function roomLabel(name: string): string {
    return name.replaceAll("_", " ");
}

/** By URL, shared by both tabs: a room deselected then selected again isn't fetched twice. */
const infoCache = new Map<string, Promise<RoomInfo | null>>();

function fetchRoomInfo(url: string): Promise<RoomInfo | null> {
    let info = infoCache.get(url);
    if (!info) {
        info = fetch(url, { headers: { Accept: "application/json" } })
            .then((response) => (response.ok ? (response.json() as Promise<RoomInfo>) : null))
            .catch(() => null)
            .then((result) => {
                if (!result) infoCache.delete(url); // try again next time
                return result;
            });
        infoCache.set(url, info);
    }
    return info;
}

/** The room blocks of `list`, in the order they are shown. */
function roomBlocks(list: HTMLElement): HTMLElement[] {
    return Array.from(list.children).filter(
        (child): child is HTMLElement => child instanceof HTMLElement && child.dataset.value !== undefined,
    );
}

/** The selected values in the order the plans are shown (what the server numbers by). */
export function roomOrder(list: HTMLElement): string[] {
    return roomBlocks(list).map((block) => block.dataset.value ?? "");
}

/** The rooms' names (without extension) in the order the plans are shown. */
export function roomNames(list: HTMLElement): string[] {
    return roomBlocks(list).map((block) => block.dataset.room ?? "");
}

/** Seats of all the rooms of `list`. */
export function seatTotal(list: HTMLElement): SeatTotal {
    const result: SeatTotal = { total: 0, pending: 0, unknown: 0 };
    for (const block of roomBlocks(list)) {
        const seats = block.dataset.seats;
        if (seats === undefined) result.pending++;
        else if (seats === "") result.unknown++;
        else result.total += Number(seats);
    }
    return result;
}

/**
 * Both tabs: one plan in `list` per room selected in `select`.
 * The plans can be reordered (drag them by their handle, or use their arrows); new rooms go at the end.
 */
export function initRoomPreviews(
    select: SelectElement,
    list: HTMLElement,
    template: HTMLTemplateElement,
    mapUrl: string,
    { onCreate, onChange, initialOrder = [], infoUrl }: RoomPreviewOptions = {},
): void {
    /** Selected value -> its block on the page. */
    const blocks = new Map<string, HTMLElement>();

    /** Arrows disabled at the ends, then tell the tab. */
    const changed = (): void => {
        const all = roomBlocks(list);
        all.forEach((block, index) => {
            const earlier = block.querySelector<HTMLButtonElement>('[data-move="earlier"]');
            const later = block.querySelector<HTMLButtonElement>('[data-move="later"]');
            if (earlier) earlier.disabled = index === 0;
            if (later) later.disabled = index === all.length - 1;
        });
        onChange?.();
    };

    const loadSeats = (block: HTMLElement, name: string): void => {
        const seatsText = block.querySelector<HTMLElement>(".room-plan-seats");
        if (!infoUrl) {
            block.dataset.seats = "";
            return;
        }

        if (seatsText) seatsText.textContent = "…";
        void fetchRoomInfo(infoUrl.replace("__file__", encodeURIComponent(name))).then((info) => {
            const seats = info?.seats;
            // "" = no count; absent = not arrived yet (see seatTotal)
            block.dataset.seats = typeof seats === "number" ? String(seats) : "";
            if (seatsText) {
                seatsText.textContent = typeof seats === "number" ? `${seats} seat${seats === 1 ? "" : "s"}` : "";
            }
            if (block.isConnected) onChange?.();
        });
    };

    const createBlock = (value: string): HTMLElement | null => {
        const block = template.content.firstElementChild?.cloneNode(true);
        if (!(block instanceof HTMLElement)) return null;

        const frame = block.querySelector<HTMLElement>(".room-plan-frame");
        const img = block.querySelector<HTMLImageElement>(".room-plan-frame img");
        const title = block.querySelector<HTMLElement>(".room-plan-title");
        const error = block.querySelector<HTMLElement>(".room-plan-error");
        if (!frame || !img) return null;

        const name = roomName(value);
        block.dataset.value = value;
        block.dataset.room = name;
        if (title) title.textContent = roomLabel(name);

        img.alt = `Plan of ${roomLabel(name)}`;
        img.draggable = false; // only the handle moves a plan
        img.addEventListener("load", () => {
            img.classList.remove("d-none");
            error?.classList.add("d-none"); // a later image (Automatic tab's preview) loaded after all
        });
        img.addEventListener("error", () => error?.classList.remove("d-none"));
        img.src = mapUrl.replace("__file__", encodeURIComponent(name));

        loadSeats(block, name);
        onCreate?.(block, frame, img);
        return block;
    };

    /** Restored order first, then the select's order. */
    const rank = (value: string): number => {
        const index = initialOrder.indexOf(value);
        return index === -1 ? Infinity : index;
    };

    /** Remove deselected rooms, add newly selected ones at the end; the others stay where they were moved. */
    const sync = (): void => {
        const selected = select.value;

        for (const [value, block] of blocks) {
            if (!selected.includes(value)) {
                block.remove();
                blocks.delete(value);
            }
        }

        const added = selected.filter((value) => !blocks.has(value)).sort((a, b) => rank(a) - rank(b));
        for (const value of added) {
            const block = createBlock(value);
            if (!block) continue;
            blocks.set(value, block);
            list.appendChild(block);
        }

        changed();
    };

    // ---------- Reorder: arrows ----------

    list.addEventListener("click", (event) => {
        if (!(event.target instanceof Element)) return;
        const button = event.target.closest<HTMLButtonElement>("[data-move]");
        const block = button?.closest<HTMLElement>("[data-value]");
        if (!button || !block || block.parentElement !== list) return;

        if (button.dataset.move === "earlier") block.previousElementSibling?.before(block);
        else if (button.dataset.move === "later") block.nextElementSibling?.after(block);
        else return;

        changed();
        // Moving the block can take the focus away from the button
        if (!button.disabled) button.focus();
    });

    // ---------- Reorder: drag and drop ----------

    /** The block being dragged. */
    let dragged: HTMLElement | null = null;

    // Only draggable while held by its handle, so clicks on the plan (manual tab) still place labels
    list.addEventListener("pointerdown", (event) => {
        if (!(event.target instanceof Element) || !event.target.closest("[data-drag-handle]")) return;
        const block = event.target.closest<HTMLElement>("[data-value]");
        if (block) block.draggable = true;
    });
    document.addEventListener("pointerup", () => {
        if (!dragged) roomBlocks(list).forEach((block) => (block.draggable = false));
    });

    list.addEventListener("dragstart", (event) => {
        if (!(event.target instanceof HTMLElement) || !event.target.draggable) return;
        dragged = event.target;
        dragged.classList.add("room-plan-dragging");
        if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", dragged.dataset.room ?? ""); // Firefox needs data to drag
        }
    });

    list.addEventListener("dragover", (event) => {
        if (!dragged || !(event.target instanceof Element)) return;
        event.preventDefault(); // allow the drop
        const target = event.target.closest<HTMLElement>("[data-value]");
        if (!target || target === dragged || target.parentElement !== list) return;

        // Left half of a plan: before it; right half: after it (reading order, also across rows)
        const rect = target.getBoundingClientRect();
        if (event.clientX < rect.left + rect.width / 2) target.before(dragged);
        else target.after(dragged);
    });

    list.addEventListener("drop", (event) => {
        if (dragged) event.preventDefault();
    });

    list.addEventListener("dragend", () => {
        if (!dragged) return;
        dragged.classList.remove("room-plan-dragging");
        dragged.draggable = false;
        dragged = null;
        changed();
    });

    select.addEventListener("change", sync);
    // Once the element is defined (by the base bundle): before, it has no value. Also shows the rooms
    // still selected after a POST re-render.
    void customElements.whenDefined("examc-select").then(sync);
}
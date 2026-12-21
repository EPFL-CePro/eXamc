import { roomLabel, roomOrder } from "./room-previews";
import { type SeatRange, SeatRangeError, seatRanges } from "./seat-ranges";

/**
 * Automatic tab: the plans on the page show their seat numbers, redrawn by the server as the settings
 * change. A change waits `delay` ms for the next one; then only the plans whose numbers, shape or
 * special file changed are asked for (room_plan_previews in rooms_plans_views.py).
 */

export interface LivePreviewOptions {
    /** room_plan_previews. */
    url: string;
    /** The plain plan of a room, "__file__" replaced by its name (for rooms left without numbers). */
    mapUrl: string;
    /** "Updating 2 plans…" and errors. */
    status: HTMLElement | null;
    /** Wait after a change before asking the server, in ms. */
    delay?: number;
}

export interface LivePreviews {
    /** Call on any change of the rooms or the form: the previews update `delay` ms after the last one. */
    schedule(): void;
}

/** What the server answers. */
interface PreviewResponse {
    ranges?: Record<string, SeatRange>;
    plans?: Record<string, string>;
    error?: string;
}

/** Shown on a plan left without numbers: its plain map. */
const EMPTY = "empty";

/** The checked radio of `name`. */
function radioValue(form: HTMLFormElement, name: string): string {
    return form.querySelector<HTMLInputElement>(`input[name="${name}"]:checked`)?.value ?? "";
}

/** An enabled number input's value, or null (empty, invalid, or disabled with special numbering). */
function numberValue(form: HTMLFormElement, name: string): number | null {
    const input = form.querySelector<HTMLInputElement>(`input[name="${name}"]`);
    if (!input || input.disabled || input.value.trim() === "") return null;
    const value = Number(input.value);
    return Number.isInteger(value) ? value : null;
}

/** The plan blocks of `list`, by selected value. */
function blocksByValue(list: HTMLElement): Map<string, HTMLElement> {
    const blocks = new Map<string, HTMLElement>();
    for (const child of Array.from(list.children)) {
        if (child instanceof HTMLElement && child.dataset.value !== undefined) blocks.set(child.dataset.value, child);
    }
    return blocks;
}

/** With special numbering, the seat ids of the room: the file says which of them get a label. */
function rangeText(range: SeatRange): string {
    const [first, last] = range;
    if (last < first) return "No seats used";
    return first === last ? `Seat ${first}` : `Seats ${first}–${last}`;
}

export function initLivePreviews(
    form: HTMLFormElement,
    list: HTMLElement,
    { url, mapUrl, status, delay = 2000 }: LivePreviewOptions,
): LivePreviews {
    const fileInput = form.querySelector<HTMLInputElement>('input[name="special_file"]');

    let timer: number | undefined;
    let running = false;
    /** A change during a request: run again once it's done. */
    let rerun = false;

    /** The chosen special file, or null. The server doesn't keep it: it's sent with every request. */
    const specialFile = (): File | null => fileInput?.files?.[0] ?? null;

    /** Tells the chosen files apart: another file, or the same one saved again, is another version. */
    const specialVersion = (file: File): string => `${file.name}:${file.size}:${file.lastModified}`;

    /** "busy" shows a spinner before the text. */
    const setStatus = (text: string, kind: "info" | "busy" | "error" = "info"): void => {
        if (!status) return;
        status.replaceChildren();
        if (kind === "busy") {
            const spinner = document.createElement("span");
            spinner.className = "spinner-border spinner-border-sm me-2";
            spinner.setAttribute("aria-hidden", "true");
            status.append(spinner);
        }
        status.append(text);
        status.classList.toggle("text-danger", kind === "error");
        status.classList.toggle("text-body-secondary", kind !== "error");
    };

    const setUpdating = (block: HTMLElement, updating: boolean): void => {
        block.classList.toggle("room-plan-updating", updating);
        block.querySelector(".room-plan-frame")?.setAttribute("aria-busy", String(updating));
    };

    /**
     * Show `src` (or the plain map) on a block, remembering what it shows. The block stays busy until
     * the image has loaded: a large plan takes a moment after the server's answer.
     */
    const show = (block: HTMLElement, key: string, src: string | null): void => {
        block.dataset.previewKey = key;
        const img = block.querySelector<HTMLImageElement>(".room-plan-frame img");
        const map = mapUrl.replace("__file__", encodeURIComponent(block.dataset.room ?? ""));
        const next = new URL(src ?? map, window.location.href).href;
        if (!img || img.src === next) {
            setUpdating(block, false);
            return;
        }

        setUpdating(block, true);
        const done = (): void => {
            // Only the latest image: an earlier one may finish loading after it was replaced
            if (img.src === next) setUpdating(block, false);
        };
        img.addEventListener("load", done, { once: true });
        img.addEventListener("error", done, { once: true });
        img.src = next;
    };

    const showRange = (block: HTMLElement, range: SeatRange): void => {
        const numbers = block.querySelector<HTMLElement>(".room-plan-numbers");
        if (numbers) numbers.textContent = rangeText(range);
    };

    const run = async (): Promise<void> => {
        if (running) {
            rerun = true;
            return;
        }

        const values = roomOrder(list);
        const blocks = blocksByValue(list);
        if (values.length === 0) {
            setStatus("");
            return;
        }

        // Every room's seat count is needed: rooms share the numbers. The last count to arrive schedules again.
        const counts = values.map((value) => blocks.get(value)?.dataset.seats);
        if (counts.some((count) => count === undefined)) return;
        const withoutSeats = values.filter((_, index) => counts[index] === "");
        if (withoutSeats.length > 0) {
            setStatus(`No seat list for: ${withoutSeats.map((value) => roomLabel(value.replace(/\.[^.]+$/, ""))).join(", ")}`, "error");
            return;
        }

        const numbering = radioValue(form, "numbering_option");
        const special = numbering === "special";
        const file = special ? specialFile() : null;
        if (special && !file) {
            setStatus("Choose a special numbering CSV file to see the plans with its labels.");
            return;
        }
        // Another special file redraws every room: which seats it labels is only known by the server
        const version = file ? specialVersion(file) : "";
        const shape = radioValue(form, "shape_to_draw");

        let ranges: SeatRange[];
        try {
            ranges = seatRanges(counts.map(Number), {
                numbering,
                filling: radioValue(form, "room_filling"),
                firstSeat: numberValue(form, "first_seat_number"),
                lastSeat: numberValue(form, "last_seat_number"),
            });
        } catch (error) {
            if (!(error instanceof SeatRangeError)) throw error;
            setStatus(error.message, "error");
            return;
        }

        const keyOf = (range: SeatRange): string =>
            range[1] < range[0] ? EMPTY : JSON.stringify([numbering, version, shape, range]);

        const wanted: string[] = [];
        values.forEach((value, index) => {
            const block = blocks.get(value);
            const range = ranges[index];
            if (!block || !range) return;
            showRange(block, range);
            if (keyOf(range) === EMPTY) {
                if (block.dataset.previewKey !== EMPTY) show(block, EMPTY, null);
            } else if (block.dataset.previewKey !== keyOf(range)) {
                wanted.push(value);
            }
        });

        if (wanted.length === 0) {
            setStatus("");
            return;
        }

        // The special file goes with it (in the form data) only with special numbering
        const body = new FormData(form);
        if (!special) body.delete("special_file");
        body.set("preview_rooms", JSON.stringify(wanted));

        wanted.forEach((value) => {
            const block = blocks.get(value);
            if (block) setUpdating(block, true);
        });

        running = true;
        /** The blocks this answer redraws: busy until their image loads (see show). */
        const redrawn = new Set<HTMLElement>();
        try {
            // The token is also in the form data; the header works even if the body can't be read for it
            const token = form.querySelector<HTMLInputElement>('input[name="csrfmiddlewaretoken"]')?.value ?? "";
            const response = await fetch(url, {
                method: "POST",
                body,
                headers: { Accept: "application/json", "X-CSRFToken": token },
                credentials: "same-origin",
            });
            if (response.status === 403) {
                setStatus("The page has expired: reload it to see the plans with these settings.", "error");
                return;
            }
            const result = (await response.json().catch(() => ({}))) as PreviewResponse;
            if (!response.ok || result.error) {
                setStatus(result.error ?? `The plans could not be updated (error ${response.status}).`, "error");
                return;
            }

            // The server's ranges (the same as computed here)
            const current = blocksByValue(list);
            for (const value of wanted) {
                const block = current.get(value);
                const range = result.ranges?.[value];
                if (!block || !range) continue;
                showRange(block, range);
                redrawn.add(block);
                show(block, keyOf(range), result.plans?.[value] ?? null);
            }
            setStatus("");
        } catch {
            setStatus("The plans could not be updated: no answer from the server.", "error");
        } finally {
            running = false;
            // The others (an error, or a room removed meanwhile) aren't busy anymore
            for (const value of wanted) {
                const block = blocks.get(value);
                if (block && !redrawn.has(block)) setUpdating(block, false);
            }
            if (rerun) {
                rerun = false;
                void run();
            }
        }
    };

    return {
        schedule(): void {
            window.clearTimeout(timer);
            timer = window.setTimeout(() => void run(), delay);
        },
    };
}

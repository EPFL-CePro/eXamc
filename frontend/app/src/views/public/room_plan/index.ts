import { initDefaultTab } from "./default-tab";
import { initManualTab } from "./manual-tab";
import { initLivePreviews } from "./plan-previews";
import { roomNames } from "./room-previews";
import { showSeatTotal } from "./seat-total";
import { syncFormWithUrl } from "./url-state";
import type { SelectElement } from "@examc/components/select/index.ts";
import { byId, requireData } from "@examc/helpers/dom.ts";
import { manageTabs } from "@examc/helpers/tabs.ts";
import { Tooltip } from "bootstrap";

import "./room-plan.scss";

/** The rooms of a tab: an <examc-select> (loaded by the base bundle), whose value is the selected file names. */
const ROOM_SELECT = "examc-select[data-room-select]";

/** A tab's room select and list of plans, if both are on the page. */
function tabRooms(pane: HTMLElement | null): { pane: HTMLElement; select: SelectElement; list: HTMLElement } | null {
    const select = pane?.querySelector<SelectElement>(ROOM_SELECT);
    const list = pane?.querySelector<HTMLElement>(".room-plans");
    return pane && select && list ? { pane, select, list } : null;
}

document.addEventListener("DOMContentLoaded", () => {
    const page = byId<HTMLElement>("rooms-plans-page");

    const defaultPane = page.querySelector<HTMLElement>('[data-room-plan-tab="default"]');
    const manualPane = page.querySelector<HTMLElement>('[data-room-plan-tab="manual"]');
    const defaultRooms = tabRooms(defaultPane);
    const manualRooms = tabRooms(manualPane);

    const template = byId<HTMLTemplateElement>("room-plan-template");
    const mapUrl = requireData(page, "mapUrl");
    const infoUrl = requireData(page, "infoUrl");

    manageTabs();

    // "Reset all" reloads the page: ask first if labels were placed on the Manual tab, they'd be lost
    page.querySelector<HTMLAnchorElement>("#btn-reset-all")?.addEventListener("click", (event) => {
        const labels = page.querySelectorAll(".print-label").length;
        if (labels > 0 && !window.confirm(`Reset all settings? The ${labels} label${labels === 1 ? "" : "s"} placed on the Manual tab will be removed.`)) {
            event.preventDefault();
        }
    });

    // Help texts of the form fields (data-bs-title): Bootstrap only shows tooltips that were created
    page.querySelectorAll<HTMLElement>('[data-bs-toggle="tooltip"]').forEach((element) => {
        Tooltip.getOrCreateInstance(element);
    });


    // ---------- Default tab ----------

    if (defaultPane) {
        const form = byId<HTMLFormElement>("default-form");

        if (!defaultRooms || !form) {
            console.error("Room plan (default tab): an element of the page is missing.", { defaultRooms, form });
        } else {
            // Settings in the URL; the rooms as ?rooms=CO_1,CM_1106, in the order of the plans
            const updateUrl = syncFormWithUrl(form, [
                { field: "csv_file", name: "rooms", values: () => roomNames(defaultRooms.list) },
            ]);
            // Post to the page's URL as it is now, so the Manual tab's settings in it survive the reload
            form.addEventListener("submit", () => {
                form.action = window.location.href;
            });

            // The plans show their numbers, redrawn by the server 2 s after the last change
            const previews = initLivePreviews(form, defaultRooms.list, {
                url: requireData(page, "previewUrl"),
                mapUrl,
                status: defaultRooms.pane.querySelector<HTMLElement>("[data-preview-status]"),
            });
            // Any setting (typing a seat number, choosing a file...); the rooms' changes come through onRoomsChange
            form.addEventListener("input", () => previews.schedule());
            form.addEventListener("change", () => previews.schedule());

            initDefaultTab({
                select: defaultRooms.select,
                list: defaultRooms.list,
                form,
                numberingInputs: Array.from(form.querySelectorAll<HTMLInputElement>('input[name="numbering_option"]')),
                specialFileRow: byId<HTMLElement>("div-special_file"),
                roomOrderInput: form.querySelector<HTMLInputElement>('input[name="room_order"]'),
                seatNumberInputs: Array.from(form.querySelectorAll<HTMLInputElement>(
                    'input[name="first_seat_number"], input[name="last_seat_number"]',
                )),
                seatNumberRow: form.querySelector<HTMLElement>("#div-seat_numbers"),
                roomFillingRow: form.querySelector<HTMLElement>("#div-room_filling"),
            }, template, mapUrl, infoUrl, () => {
                // "Seats available" next to the tab's "Selected rooms"
                showSeatTotal(defaultRooms.pane.querySelector<HTMLElement>("[data-total-seats]"), defaultRooms.list);
                // Also runs once the rooms are shown, after the page loads: not before, or they'd be lost
                updateUrl();
                previews.schedule();
            });
        }
    }

    // ---------- Manual tab ----------

    if (manualPane) {
        const form = byId<HTMLFormElement>("manual-form");
        const prefixInput = byId<HTMLInputElement>("prefix-input");
        const downloadButton = byId<HTMLButtonElement>("btn-download-plans");
        const undoButton = byId<HTMLButtonElement>("btn-undo-label");

        if (!manualRooms) {
            console.error("Room plan (manual tab): an element of the page is missing.", { manualRooms });
        } else {
            // Field names carry the form's prefix ("special-")
            const updateUrl = syncFormWithUrl(form, [
                { field: "special-img_file", name: "special-rooms", values: () => roomNames(manualRooms.list) },
            ]);

            initManualTab({
                select: manualRooms.select,
                list: manualRooms.list,
                form,
                // The field name depends on the form's prefix (e.g. "manual-numbering_option")
                numberingInputs: Array.from(
                    form.querySelectorAll<HTMLInputElement>('input[type="radio"][name$="numbering_option"]'),
                ),
                prefixInput,
                downloadButton,
                undoButton,
                downloadError: page.querySelector<HTMLElement>("#manual-download-error"),
            }, template, mapUrl, {
                // The PDFs are made on the server, from the placed labels
                pdfUrl: requireData(page, "manualPdfUrl"),
                csrfToken: form.querySelector<HTMLInputElement>('input[name="csrfmiddlewaretoken"]')?.value ?? "",
                infoUrl,
                onRoomsChange: () => {
                    showSeatTotal(manualRooms.pane.querySelector<HTMLElement>("[data-total-seats]"), manualRooms.list);
                    updateUrl();
                },
            });
        }
    }
});
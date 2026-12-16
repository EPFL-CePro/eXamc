/** One room of the Manual tab, as sent to the server: its labels, in % of the plan image. */
export interface ManualRoomLabels {
    /** The room's name, without extension ("CO_1"). */
    room: string;
    labels: { x: number; y: number; text: string }[];
}

export interface ManualPlansRequest {
    rooms: ManualRoomLabels[];
    shape: string;
    /** "single" (one PDF) or "per_room" (a ZIP of one PDF per room). */
    pdf_output: string;
}

function saveBlob(blob: Blob, fileName: string): void {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = fileName;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
}

/** The file name in a Content-Disposition header (attachment; filename="seat_maps.pdf"), if any. */
function fileNameFrom(header: string | null): string | null {
    if (!header) return null;
    const encoded = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(header);
    if (encoded?.[1]) {
        try {
            return decodeURIComponent(encoded[1]);
        } catch {
            // fall back to the plain name
        }
    }
    return /filename="?([^";]+)"?/.exec(header)?.[1] ?? null;
}

/**
 * Manual tab download: the server draws the labels on the plans, with the same marks as the
 * Automatic tab, and returns a PDF (or a ZIP of PDFs), saved here.
 * Throws an Error with the server's message (meant for the user) if it fails.
 */
export async function downloadManualPlans(url: string, csrfToken: string, request: ManualPlansRequest): Promise<void> {
    const response = await fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
        body: JSON.stringify(request),
    });

    if (!response.ok) {
        const message = (await response.text()).trim();
        throw new Error(message || `The download failed (error ${response.status}).`);
    }

    const blob = await response.blob();
    saveBlob(blob, fileNameFrom(response.headers.get("Content-Disposition")) ?? "seat_maps.pdf");
}
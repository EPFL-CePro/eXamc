import html2canvas from "html2canvas-pro";
import { jsPDF, type jsPDFOptions } from "jspdf";
import { autoTable, type Cell, type CellDef, type FontStyle } from "jspdf-autotable";
import { byId, requireData } from '@examc/helpers/dom.ts';
import { LoadingModal } from '@examc/modals/loading.ts';


const marginMM = 10;
const titleFontSize = 14;
const subtitleFontSize = 12;
/** Space between the title and the content. */
const titleSpacingMM = 8;
/** Space between the title and the subtitle, and between the subtitle and the content. */
const subtitleSpacingMM = 10;
/** Space between two blocks of content. */
const blockSpacingMM = 4;

/** Size of a CSS pixel, in mm (96 CSS pixels per inch). */
const mmPerPx = 25.4 / 96;
/** Size of a typographic point, in mm. */
const mmPerPt = 25.4 / 72;
const lineHeightRatio = 1.25;

/** Height of the table rows holding a chart. */
const chartRowHeightMM = 26;
/** Radius of the colored dots (e.g. a question's remark) in tables. */
const dotRadiusMM = 1.3;

/** Line under each table row, like Bootstrap's table border. */
const rowLineColor: Rgb = [222, 226, 230];
const rowLineWidthMM = 0.1;

/** Font size (pt) of text blocks, by tag; other text blocks use the paragraph's size. */
const textFontSizes: Record<string, number> = { H1: 20, H2: 16, H3: 14, H4: 13, H5: 12, H6: 11 };
const paragraphFontSize = 10;

/** Inline elements a text block may contain and still be written as text. */
const inlineTextTags = new Set(["A", "ABBR", "B", "BR", "CODE", "EM", "SMALL", "SPAN", "STRONG", "SUB", "SUP", "U"]);

/** Elements left out of exports: controls aren't content. */
const skippedTags = new Set(["BUTTON", "INPUT", "SELECT", "TEXTAREA", "SCRIPT", "STYLE", "TEMPLATE", "NOSCRIPT"]);

type Rgb = [number, number, number];
type Rgba = [number, number, number, number];

/** A piece of a cell's text in one color, e.g. the green value in "Achievement: 80%". */
interface TextRun {
    text: string;
    color: Rgb;
}

export interface RenderElToPdfOptions {
    /** The element to export. */
    el: HTMLElement | null;
    /** Name of the downloaded file. Defaults to "document.pdf". */
    fileName?: string;
    /** Text centered at the top of the first page. */
    title?: string;
    /** Text centered under the title. */
    subtitle?: string;
    /** Page size, e.g. "a4" or "letter". Defaults to "a4". */
    pageFormat?: jsPDFOptions["format"];
    /** "p" (portrait) or "l" (landscape). Defaults to portrait. */
    orientation?: jsPDFOptions["orientation"];
}

// ---------------------------------------------------------------------------
// Element helpers
// ---------------------------------------------------------------------------

/**
 * Whether an element is part of the export: shown on the page, not a control, and not marked
 * with data-pdf-skip.
 */
function isExported(element: Element): element is HTMLElement {
    return element instanceof HTMLElement
        && !skippedTags.has(element.tagName)
        && !element.hasAttribute("data-pdf-skip")
        && element.getClientRects().length > 0
        && getComputedStyle(element).visibility !== "hidden";
}

/** Whether an element only holds text (and inline formatting), so it can be written as text. */
function isTextOnly(element: HTMLElement): boolean {
    return (element.textContent ?? "").trim() !== ""
        && Array.from(element.querySelectorAll("*")).every((child) => inlineTextTags.has(child.tagName));
}

// ---------------------------------------------------------------------------
// Colors
// ---------------------------------------------------------------------------

/**
 * The [r, g, b, a] of the first rgb()/rgba() color in a computed CSS value
 * ("rgb(0, 128, 0)", "rgba(0, 0, 0, 0.05) 0px 0px 0px 9999px inset").
 *
 * @return Its components, or null if it can't be read.
 */
function rgbaComponents(value: string): Rgba | null {
    const match = value.match(/rgba?\(([^)]+)\)/);
    if (!match?.[1]) return null;
    const [r, g, b, a = 1] = match[1].split(/[\s,/]+/).filter(Boolean).map(Number);
    if (r === undefined || g === undefined || b === undefined) return null;
    return [r, g, b, a].some(Number.isNaN) ? null : [r, g, b, a];
}

/**
 * The [r, g, b] of a computed CSS color ("rgb(0, 128, 0)").
 *
 * @return Its components, or null if it can't be read.
 */
function rgbComponents(color: string): Rgb | null {
    const rgba = rgbaComponents(color);
    return rgba ? [rgba[0], rgba[1], rgba[2]] : null;
}

/** A translucent color painted over an opaque one. */
function blend(under: Rgb, [r, g, b, a]: Rgba): Rgb {
    return [
        Math.round(r * a + under[0] * (1 - a)),
        Math.round(g * a + under[1] * (1 - a)),
        Math.round(b * a + under[2] * (1 - a)),
    ];
}

/**
 * A cell's background as it looks on the page, on a white page: the row's and the cell's
 * background colors, plus the inset box-shadow Bootstrap paints its stripes and contextual
 * colors (table-striped, table-success, table-active…) with.
 *
 * @return The color, or null if the cell is white.
 */
function cellBackground(cell: HTMLTableCellElement): Rgb | null {
    let color: Rgb = [255, 255, 255];
    const layers = [cell.parentElement, cell].filter((el): el is HTMLElement => el instanceof HTMLElement);

    for (const layer of layers) {
        const style = getComputedStyle(layer);
        const background = rgbaComponents(style.backgroundColor);
        if (background && background[3] > 0) color = blend(color, background);

        if (style.boxShadow.includes("inset")) {
            const shadow = rgbaComponents(style.boxShadow);
            if (shadow && shadow[3] > 0) color = blend(color, shadow);
        }
    }
    return color.every((component) => component === 255) ? null : color;
}

/**
 * A cell's lines, as autoTable line widths (mm): the row line under it, plus a line on each side
 * that has a border on the page (e.g. Bootstrap's border-start between columns).
 */
function cellLineWidths(cell: HTMLElement): { top: number; right: number; bottom: number; left: number } {
    const style = getComputedStyle(cell);
    const hasBorder = (side: "left" | "right"): boolean =>
        style.getPropertyValue(`border-${side}-style`) !== "none"
        && parseFloat(style.getPropertyValue(`border-${side}-width`)) > 0;

    return {
        top: 0,
        right: hasBorder("right") ? rowLineWidthMM : 0,
        bottom: rowLineWidthMM,
        left: hasBorder("left") ? rowLineWidthMM : 0,
    };
}

/** autoTable's font style for an element's computed weight and style. */
function fontStyleOf(style: CSSStyleDeclaration): FontStyle {
    const bold = Number(style.fontWeight) >= 600;
    const italic = style.fontStyle === "italic" || style.fontStyle === "oblique";
    return bold && italic ? "bolditalic" : bold ? "bold" : italic ? "italic" : "normal";
}

/**
 * A cell's text split into runs of one color each, e.g. "Achievement: " in the text color
 * followed by the value in green.
 */
function textRuns(cell: HTMLElement): TextRun[] {
    const runs: TextRun[] = [];
    const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);

    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        const text = (node.textContent ?? "").replace(/\s+/g, " ");
        if (!text.trim() || !node.parentElement) continue;

        const color = rgbComponents(getComputedStyle(node.parentElement).color) ?? [0, 0, 0];
        const last = runs[runs.length - 1];
        if (last && last.color.join() === color.join()) last.text += text;
        else runs.push({ text, color });
    }

    const first = runs[0];
    const last = runs[runs.length - 1];
    if (first) first.text = first.text.trimStart();
    if (last) last.text = last.text.trimEnd();
    return runs.filter((run) => run.text !== "");
}

/**
 * A table's rows as autoTable cells, keeping the page's cell elements (charts, dots and colors are
 * read from them). A DataTable with a scrolling body keeps its visible header in a separate table:
 * the header is read from there.
 */
function tableRows(table: HTMLTableElement): { head: CellDef[][]; body: CellDef[][] } {
    const toCells = (row: HTMLTableRowElement): CellDef[] =>
        Array.from(row.cells, (cell) => ({
            content: cell.innerText.trim(),
            colSpan: cell.colSpan,
            rowSpan: cell.rowSpan,
            _element: cell,
        }));

    const headerTable = table.closest(".dt-container")?.querySelector<HTMLTableElement>(".dt-scroll-head table") ?? table;
    return {
        head: Array.from(headerTable.tHead?.rows ?? [], toCells),
        body: Array.from(table.tBodies).flatMap((section) => Array.from(section.rows, toCells)),
    };
}

// ---------------------------------------------------------------------------
// Writing
// ---------------------------------------------------------------------------

/** Writes blocks of content from the top of the document down, adding pages as needed. */
class PdfWriter {
    /** Where the next block goes, from the current page's top, in mm. */
    private y: number;

    constructor(readonly pdf: jsPDF, startY: number) {
        this.y = startY;
    }

    private get pageHeight(): number {
        return this.pdf.internal.pageSize.getHeight();
    }

    private get usableWidth(): number {
        return this.pdf.internal.pageSize.getWidth() - 2 * marginMM;
    }

    /** Free height left on the current page. */
    private get spaceLeft(): number {
        return this.pageHeight - marginMM - this.y;
    }

    /** Starts a new page if a block of this height doesn't fit on the current one. */
    private ensureSpace(heightMM: number): void {
        if (heightMM > this.spaceLeft && this.y > marginMM) {
            this.pdf.addPage();
            this.y = marginMM;
        }
    }

    /** Leaves space before the next block, unless it starts a page. */
    private gap(): void {
        if (this.y > marginMM) this.y += blockSpacingMM;
    }

    /** A text block (heading or paragraph), wrapped to the page's width. */
    text(element: HTMLElement): void {
        const fontSize = textFontSizes[element.tagName] ?? paragraphFontSize;
        const lineHeight = fontSize * mmPerPt * lineHeightRatio;

        this.gap();
        this.pdf.setFont("helvetica", element.tagName in textFontSizes ? "bold" : "normal");
        this.pdf.setFontSize(fontSize);
        this.pdf.setTextColor(...(rgbComponents(getComputedStyle(element).color) ?? [0, 0, 0]));

        const lines = this.pdf.splitTextToSize(element.innerText.trim(), this.usableWidth) as string[];
        for (const line of lines) {
            this.ensureSpace(lineHeight);
            this.pdf.text(line, marginMM, this.y + fontSize * mmPerPt); // y is the text's baseline
            this.y += lineHeight;
        }
        this.pdf.setFont("helvetica", "normal");
        this.pdf.setTextColor(0, 0, 0);
    }

    /**
     * An image, at its size on the page (shrunk to the page's width if wider). Images taller than
     * a page are cut across as many pages as needed.
     *
     * @param canvas - The image.
     * @param cssWidth - Its width on the page, in CSS pixels.
     */
    image(canvas: HTMLCanvasElement, cssWidth: number): void {
        if (canvas.width === 0 || canvas.height === 0) return;

        const widthMM = Math.min(cssWidth * mmPerPx, this.usableWidth);
        const pxPerMM = canvas.width / widthMM;
        const heightMM = canvas.height / pxPerMM;

        this.gap();
        this.ensureSpace(Math.min(heightMM, this.pageHeight - 2 * marginMM));

        let sliceTopPx = 0;
        while (sliceTopPx < canvas.height) {
            if (sliceTopPx > 0) {
                this.pdf.addPage();
                this.y = marginMM;
            }
            const sliceHeightPx = Math.min(Math.floor(this.spaceLeft * pxPerMM), canvas.height - sliceTopPx);

            const slice = document.createElement("canvas");
            slice.width = canvas.width;
            slice.height = sliceHeightPx;
            const ctx = slice.getContext("2d");
            if (!ctx) throw new Error("Couldn't initialize 2D canvas for renderElToPdf!");
            ctx.drawImage(canvas, 0, sliceTopPx, canvas.width, sliceHeightPx, 0, 0, canvas.width, sliceHeightPx);

            this.pdf.addImage(slice.toDataURL("image/png"), "PNG", marginMM, this.y, widthMM, sliceHeightPx / pxPerMM);
            this.y += sliceHeightPx / pxPerMM;
            sliceTopPx += sliceHeightPx;
        }
    }

    /** Any other block, captured as it looks on the page. */
    async raster(element: HTMLElement): Promise<void> {
        const canvas = await html2canvas(element, {
            backgroundColor: null, // transparent: what's behind the element shows through
            scale: Math.max(window.devicePixelRatio || 1, 2),
        });
        this.image(canvas, element.getBoundingClientRect().width);
    }

    /**
     * Text in several colors on one line of a cell, aligned like the cell's own text would be.
     * Its vertical position centers the letters in the cell (cells are vertically centered).
     */
    private drawRuns(cell: Cell, runs: TextRun[]): void {
        const pdf = this.pdf;
        pdf.setFont(cell.styles.font, cell.styles.fontStyle);
        pdf.setFontSize(cell.styles.fontSize);

        const totalWidth = runs.reduce((width, run) => width + pdf.getTextWidth(run.text), 0);
        const left = cell.x + cell.padding("left");
        const right = cell.x + cell.width - cell.padding("right");
        let x = cell.styles.halign === "center" ? (left + right - totalWidth) / 2
            : cell.styles.halign === "right" ? right - totalWidth
            : left;
        const baseline = cell.y + cell.height / 2 + cell.styles.fontSize * mmPerPt * 0.35;

        for (const run of runs) {
            pdf.setTextColor(...run.color);
            pdf.text(run.text, x, baseline);
            x += pdf.getTextWidth(run.text);
        }
        pdf.setTextColor(0, 0, 0);
        pdf.setFont("helvetica", "normal");
    }

    /**
     * A table, as a real PDF table: selectable text, rows never cut across pages, the header
     * repeated on each page. Body cells keep their colors from the page (text, background,
     * stripes, bold), including text in several colors on one line. Charts in cells are added as
     * images, colored dots as circles.
     */
    table(table: HTMLTableElement): void {
        const { head, body } = tableRows(table);
        // autoTable replaces a cell's raw input by its _element when there is one.
        const elementOf = (raw: unknown): HTMLTableCellElement | undefined =>
            raw instanceof HTMLTableCellElement ? raw : undefined;
        /** Cells whose text has several colors: drawn by drawRuns instead of autoTable. */
        const multicolorCells = new WeakMap<Cell, TextRun[]>();

        this.gap();
        autoTable(this.pdf, {
            head,
            body,
            startY: this.y,
            margin: { top: marginMM, right: marginMM, bottom: marginMM, left: marginMM },
            // Colors and stripes come from the page, so the theme adds none of its own.
            theme: "plain",
            rowPageBreak: "avoid",
            styles: {
                fontSize: 8,
                valign: "middle",
                overflow: "linebreak",
                lineColor: rowLineColor,
                lineWidth: { bottom: rowLineWidthMM },
            },
            headStyles: { fillColor: [33, 37, 41], textColor: [255, 255, 255], fontStyle: "bold" },

            didParseCell: ({ cell, section }) => {
                const element = elementOf(cell.raw);
                if (!element) return;

                // Vertical lines between columns, where the page has them.
                cell.styles.lineWidth = cellLineWidths(element);

                // Body cells keep their background from the page (stripes, highlights), chart cells
                // included: charts are transparent, so their row's color shows through.
                if (section === "body") {
                    const background = cellBackground(element);
                    if (background) cell.styles.fillColor = background;
                }

                // Cells holding a chart: no text, a height (the cell's data-pdf-height in mm, if set)
                // and a minimum width: the cell's data-pdf-width (mm) if set, else its share of the
                // table's width on the page. The column may grow; the other columns size themselves.
                if (element.querySelector("canvas")) {
                    cell.text = [];
                    cell.styles.minCellHeight = Number(element.dataset["pdfHeight"]) || chartRowHeightMM;

                    const explicitWidth = Number(element.dataset["pdfWidth"]);
                    const share = element.getBoundingClientRect().width / table.getBoundingClientRect().width;
                    cell.styles.minCellWidth = explicitWidth > 0 ? explicitWidth : share * this.usableWidth;
                    return;
                }

                // The header keeps the dark style above; body cells look like on the page.
                if (section !== "body") return;

                const style = getComputedStyle(element);
                cell.styles.textColor = rgbComponents(style.color) ?? [0, 0, 0];
                cell.styles.fontStyle = fontStyleOf(style);

                const runs = textRuns(element);
                const firstRun = runs[0];
                if (runs.length === 1 && firstRun) cell.styles.textColor = firstRun.color;
                else if (runs.length > 1) multicolorCells.set(cell, runs);
            },

            // A multicolor cell's text is drawn by drawRuns when it fits on one line; layout is
            // already done, so clearing the text only skips autoTable's single-color drawing.
            // When it wraps, autoTable draws it, in the cell's color.
            willDrawCell: ({ cell }) => {
                if (!multicolorCells.has(cell)) return;
                if (cell.text.length === 1) cell.text = [];
                else multicolorCells.delete(cell);
            },

            // Multicolor text, charts and dots are drawn over their cells.
            didDrawCell: ({ cell }) => {
                const runs = multicolorCells.get(cell);
                if (runs) this.drawRuns(cell, runs);

                const element = elementOf(cell.raw);
                if (!element) return;

                const canvas = element.querySelector("canvas");
                if (canvas && canvas.width > 0 && canvas.height > 0) {
                    const ratio = canvas.width / canvas.height;
                    let width = cell.width - 2;
                    let height = width / ratio;
                    if (height > cell.height - 2) {
                        height = cell.height - 2;
                        width = height * ratio;
                    }
                    this.pdf.addImage(canvas.toDataURL("image/png"), "PNG",
                        cell.x + (cell.width - width) / 2, cell.y + (cell.height - height) / 2, width, height);
                }

                const dot = element.querySelector("i.fa-circle");
                const color = dot ? rgbComponents(getComputedStyle(dot).color) : null;
                if (color) {
                    this.pdf.setFillColor(...color);
                    this.pdf.circle(cell.x + cell.width / 2, cell.y + cell.height / 2, dotRadiusMM, "F");
                }
            },
        });

        // autoTable may have added pages: continue under the table, on its last page.
        const finalY = (this.pdf as jsPDF & { lastAutoTable?: { finalY?: number } }).lastAutoTable?.finalY;
        this.y = finalY ?? this.y;
    }

    /**
     * An element of the page: tables become PDF tables, charts images, text blocks text.
     * Containers holding a table or a chart are walked into; any other block is captured as an image.
     */
    async block(element: Element): Promise<void> {
        if (!isExported(element)) return;

        if (element instanceof HTMLTableElement) {
            // DataTables' copies of the header and footer, kept for scrolling, are read with the table itself.
            if (!element.closest(".dt-scroll-head, .dt-scroll-foot")) this.table(element);
        } else if (element instanceof HTMLCanvasElement) {
            this.image(element, element.getBoundingClientRect().width);
        } else if (isTextOnly(element)) {
            this.text(element);
        } else if (element.querySelector("table, canvas")) {
            for (const child of Array.from(element.children)) await this.block(child);
        } else {
            await this.raster(element);
        }
    }
}

/**
 * Draws the document's title and subtitle, at the top of the first page.
 *
 * @return Where the content starts, from the page's top, in mm.
 */
function drawTitles(pdf: jsPDF, title?: string, subtitle?: string): number {
    const pageWidth = pdf.internal.pageSize.getWidth();
    let bodyTopMM = marginMM;
    if (title) {
        pdf.setFontSize(titleFontSize);
        pdf.text(title, pageWidth / 2, marginMM, { align: "center" });
        bodyTopMM += titleSpacingMM;

        if (subtitle) {
            pdf.setFontSize(subtitleFontSize);
            pdf.text(subtitle, pageWidth / 2, marginMM + subtitleSpacingMM, { align: "center" });
            bodyTopMM += subtitleSpacingMM;
        }
    }
    return bodyTopMM;
}

/**
 * Downloads an element of the page as a PDF, keeping what can be kept as real PDF content:
 * tables become PDF tables (selectable text, rows never cut, header repeated on each page,
 * colors kept), charts images, headings and paragraphs text. Anything else is captured as it
 * looks on the page. Controls (buttons, inputs) and elements marked data-pdf-skip are left out.
 *
 * @param options - What to export and how.
 * @throws If no element is given.
 */
export async function renderElToPdf(options: RenderElToPdfOptions): Promise<void> {
    const { el, fileName = "document.pdf", title, subtitle, pageFormat = "a4", orientation = "p" } = options;
    if (!el) throw new Error("A valid HTMLElement wasn't passed to renderElToPdf");

    const pdf = new jsPDF({ orientation, unit: "mm", format: pageFormat });
    const writer = new PdfWriter(pdf, drawTitles(pdf, title, subtitle));
    await writer.block(el);

    pdf.save(fileName);
}

/**
 * The PDF download buttons ([data-pdf-element]) export a part of the page. Required:
 * data-pdf-element (id of the element), data-pdf-file, data-pdf-title. Optional:
 * data-pdf-subtitle, data-pdf-page-format ("a4" by default, e.g. "a3") and data-pdf-orientation
 * ("p" for portrait; landscape by default).
 *
 * @param {HTMLElement} root - The page.
 */
export function initPdfDownloads(root?: HTMLElement): void {
    if (!root) root = document.body;

    root.addEventListener('click', (event) => {
        const button = (event.target as Element).closest<HTMLElement>('[data-pdf-element]');
        if (!button) return;

        const subtitle = button.dataset['pdfSubtitle'];
        new LoadingModal(() => renderElToPdf({
            el: byId(requireData(button, 'pdfElement')),
            fileName: requireData(button, 'pdfFile'),
            title: requireData(button, 'pdfTitle'),
            pageFormat: button.dataset['pdfPageFormat'] || 'a4',
            ...(subtitle ? { subtitle } : {}),
            orientation: button.dataset['pdfOrientation'] === 'p' ? 'p' : 'l',
        })).result.catch((error: unknown) => console.error('Could not create the PDF', error));
    });
}

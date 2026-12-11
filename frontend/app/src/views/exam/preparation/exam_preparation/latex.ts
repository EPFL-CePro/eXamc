import type { SelectElement } from "@examc/components/select/index.ts";
import { byId } from "@examc/helpers/dom.ts";
import { getText, parseJson, postText } from "@examc/helpers/http.ts";

import { URLS } from "./config.ts";
import { withQuery, withSpinner } from "./ajax.ts";
import { showSaveToast } from "./save-toast.ts";
import { LocalModal } from "@examc/modals/local.ts";

// Edit LaTeX file management

export async function openEditLaTeXFileDialog(type: string): Promise<void> {
    try {
        // The server answers [path, contents]
        const text = await withSpinner(true, () => getText(withQuery(URLS.editLatexFile, { type })));
        byId<HTMLTextAreaElement>("latex_source_text").value = parseJson<string[]>(text)?.[1] ?? "";
        byId("edit_latex_file_modal_title").innerText = "Edit " + type;
        byId("edit_latex_file_type").innerText = type;
        new LocalModal(byId("edit_latex_file_modal")).show();
    } catch (error) {
        console.error("[preparation] LaTeX request failed:", error);
        showSaveToast("Unable to load the LaTeX file.", true);
    }
}

export async function saveEditedLaTeXFile(): Promise<void> {
    const data = {
        source: byId<HTMLTextAreaElement>("latex_source_text").value,
        type: byId("edit_latex_file_type").innerText,
    };

    try {
        await withSpinner(true, () => postText(URLS.saveLatexFile, data));
        new LocalModal(byId("edit_latex_file_modal")).hide();
    } catch (error) {
        console.error("[preparation] LaTeX request failed:", error);
        showSaveToast("Not saved: the LaTeX file could not be saved.", true);
    }
}

// LaTeX packages management: an <examc-select> of the available packages

interface PackagesResponse {
    latex_available_packages?: (string | { name?: string })[];
    used_packages?: string[];
}

const packagesSelect = (): SelectElement => byId<SelectElement>("latex_packages_select");

function packageNames(rawPackages: PackagesResponse["latex_available_packages"]): string[] {
    return (rawPackages ?? [])
        .map((pkg) => (typeof pkg === "string" ? pkg : pkg.name))
        .filter((name): name is string => Boolean(name));
}

export async function openEditLaTeXPackagesDialog(type: string): Promise<void> {
    try {
        const text = await withSpinner(true, () => getText(withQuery(URLS.editLatexPackages, { type })));
        const data = parseJson<PackagesResponse>(text) ?? {};
        const used = (data.used_packages ?? []).filter(Boolean);

        // The used packages are choices too, even if no longer available: removed, they can be added back
        const select = packagesSelect();
        select.options = [...new Set([...packageNames(data.latex_available_packages), ...used])]
            .sort((a, b) => a.localeCompare(b));
        select.value = used;

        new LocalModal(byId("edit_latex_packages_modal")).show();
    } catch (error) {
        console.error("[preparation] LaTeX request failed:", error);
        showSaveToast("Unable to load the LaTeX packages.", true);
    }
}

export async function saveEditedLaTeXPackages(): Promise<void> {
    try {
        await withSpinner(true, () => postText(URLS.saveLatexPackages, { "new_used_packages[]": packagesSelect().value }));
        new LocalModal(byId("edit_latex_packages_modal")).hide();
    } catch (error) {
        console.error("[preparation] LaTeX request failed:", error);
        showSaveToast("Not saved: the LaTeX packages could not be saved.", true);
    }
}

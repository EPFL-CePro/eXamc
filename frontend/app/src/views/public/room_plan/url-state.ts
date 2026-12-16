/**
 * A form's settings in the page URL (?numbering_option=special&...), so a link reopens the page with them.
 * Only settings that differ from their default are written; the server fills the form from the URL
 * when the page opens (url_settings.py).
 */

/** Field name -> its values, as a browser submits them. */
type FieldValues = Record<string, string[]>;

function parseDefaults(raw: string | undefined): FieldValues {
    if (!raw) return {};
    try {
        const parsed: unknown = JSON.parse(raw);
        return typeof parsed === "object" && parsed !== null ? (parsed as FieldValues) : {};
    } catch {
        return {};
    }
}

/** A field written to the URL under another name, with other values (e.g. the rooms as ?rooms=CO_1,CM_1106). */
export interface UrlParam {
    /** The form field it replaces in the URL. */
    field: string;
    /** Its name in the URL. */
    name: string;
    /** Its values, in order, written as one parameter separated by commas; left out when there are none. */
    values: () => string[];
}

function sameValues(a: string[], b: string[]): boolean {
    return a.length === b.length && a.every((value, index) => value === b[index]);
}

/**
 * Keep the URL in step with `form`: its defaults come from its data-url-defaults (JSON, by field name).
 * Hidden fields, file fields and the CSRF token stay out of the URL. `renamed` fields are written
 * under their own name and values instead, e.g. the rooms in the order of the plans, without extension.
 * The URL's other parameters (e.g. another form's) are kept. Returns the update function: call it when
 * something the form events don't report changes (e.g. a plan was moved).
 */
export function syncFormWithUrl(form: HTMLFormElement, renamed: UrlParam[] = []): () => void {
    const defaults = parseDefaults(form.dataset.urlDefaults);
    if (Object.keys(defaults).length === 0) {
        // Without them every setting looks changed and goes in the URL
        console.warn(`URL settings: no defaults for #${form.id} (its data-url-defaults is missing or empty).`);
    }

    /** The form's field names that belong in the URL. */
    const fieldNames = (): Set<string> => {
        const names = new Set<string>(Object.keys(defaults));
        for (const element of Array.from(form.elements)) {
            const name = element.getAttribute("name");
            if (!name || name === "csrfmiddlewaretoken") continue;
            if (element instanceof HTMLInputElement && (element.type === "hidden" || element.type === "file")) {
                names.delete(name);
                continue;
            }
            names.add(name);
        }
        return names;
    };

    const update = (): void => {
        const data = new FormData(form);
        const params = new URLSearchParams(window.location.search);
        const renamedFields = new Set(renamed.map((param) => param.field));

        for (const name of fieldNames()) {
            params.delete(name);
            if (renamedFields.has(name)) continue;

            const values = data.getAll(name)
                .filter((value): value is string => typeof value === "string" && value !== "");
            const defaultValues = (defaults[name] ?? []).filter((value) => value !== "");
            if (!sameValues(values, defaultValues)) {
                for (const value of values) params.append(name, value);
            }
        }

        for (const param of renamed) {
            params.delete(param.name);
            const values = param.values().filter((value) => value !== "");
            if (values.length > 0) params.set(param.name, values.join(","));
        }

        // Commas are fine in a query string: keep them readable (?rooms=CO_1,CM_1106, not CO_1%2CCM_1106)
        const query = params.toString().replaceAll("%2C", ",");
        const url = `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`;
        if (url !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
            window.history.replaceState(window.history.state, "", url);
        }
    };

    form.addEventListener("input", update);
    form.addEventListener("change", update);
    return update;
}
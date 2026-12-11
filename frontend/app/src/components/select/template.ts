import type { SelectOption } from './types.ts';

/** The parts of the select's markup used by the element. */
export interface SelectParts {
    /** The field: the chips, then the search input. */
    control: HTMLElement;
    chips: HTMLElement;
    input: HTMLInputElement;
    /** The choices, in a popover: in the top layer, so a scrolling dialog doesn't clip it. */
    list: HTMLElement;
    /** Announces additions and removals to screen readers. */
    status: HTMLElement;
}

const TEMPLATE = `
    <div data-part="control" class="examc-select-control form-control">
        <span data-part="chips" class="examc-select-chips"></span>
        <input data-part="input" type="text" class="examc-select-input" role="combobox"
               aria-autocomplete="list" aria-expanded="false" autocomplete="off" spellcheck="false">
    </div>
    <div data-part="list" class="examc-select-list" role="listbox" popover="manual"></div>
    <span data-part="status" class="visually-hidden" aria-live="polite"></span>
`;

/**
 * Builds the select's markup in its element (its children are replaced).
 *
 * @param {HTMLElement} host - The select element.
 * @param {string} id - A unique id, the prefix of the ids of the parts.
 * @return {SelectParts} The parts the element uses.
 */
export function render(host: HTMLElement, id: string): SelectParts {
    host.innerHTML = TEMPLATE;
    const part = <T extends HTMLElement>(name: string): T => host.querySelector<T>(`[data-part="${name}"]`)!;

    const input = part<HTMLInputElement>('input');
    const list = part('list');
    list.id = `${id}-list`;
    input.setAttribute('aria-controls', list.id);

    return { control: part('control'), chips: part('chips'), input, list, status: part('status') };
}

/**
 * A selected value: a button that removes it. A single select's value is the whole field: clicking it
 * opens the list, and only its cross (or Delete / Backspace) removes it.
 */
export function chipNode(value: string, label: string, disabled: boolean, single: boolean): HTMLButtonElement {
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'examc-select-chip';
    chip.dataset['value'] = value;
    chip.disabled = disabled;
    chip.title = single ? label : `Remove ${label}`;
    chip.setAttribute('aria-label', single ? `${label}, Delete to clear` : `Remove ${label}`);

    // Set as text: labels can be anything the user or the server wrote
    const text = document.createElement('span');
    text.textContent = label;
    chip.append(text);
    chip.insertAdjacentHTML('beforeend', `<i class="fa-solid fa-xmark examc-select-remove"${single ? ' title="Clear"' : ''} aria-hidden="true"></i>`);
    return chip;
}

/** A choice of the list. */
export function optionNode(id: string, option: SelectOption & { label: string }, index: number): HTMLElement {
    const node = document.createElement('div');
    node.id = id;
    node.className = 'examc-select-option';
    node.role = 'option';
    node.dataset['index'] = String(index);
    node.setAttribute('aria-selected', 'false');
    if (option.disabled) node.setAttribute('aria-disabled', 'true');
    node.textContent = option.label;
    return node;
}

/** A line of the list that isn't a choice ("No match", "12 more..."). */
export function noteNode(text: string): HTMLElement {
    const node = document.createElement('div');
    node.className = 'examc-select-note';
    node.role = 'presentation';
    node.textContent = text;
    return node;
}
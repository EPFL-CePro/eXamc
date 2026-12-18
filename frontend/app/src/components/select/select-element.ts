import { chipNode, noteNode, optionNode, render, type SelectParts } from './template.ts';
import type { SelectOption } from './types.ts';

const DEFAULT_MAX_RESULTS = 50;
/** Space between the field and the list, in pixels. */
const LIST_GAP = 4;

/** A choice, with its label worked out. */
type Choice = SelectOption & { label: string };

let nextId = 0;

/** Lowercases and strips accents, so the search ignores case and diacritics. */
const normalize = (text: string): string => text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();

/** Spaces, underscores and dashes: left out of the search with `ignore-separators`. */
const SEPARATORS = /[\s_\-\u2010-\u2015]+/gu;

function toChoice(option: string | SelectOption): Choice {
    return typeof option === 'string' ? { value: option, label: option } : { ...option, label: option.label || option.value };
}

/**
 * The `<option>` children the page gave, the values they select, and the label of an empty one
 * (`<option value="">Choose...</option>`, e.g. Django's "---------"): no value, so not a choice.
 */
function readOptionElements(host: HTMLElement): { options: Choice[]; selected: string[]; emptyLabel: string } {
    const options: Choice[] = [];
    const selected: string[] = [];
    let emptyLabel = '';
    host.querySelectorAll<HTMLOptionElement>(':scope > option').forEach((element) => {
        if (element.value === '') {
            emptyLabel ||= element.label;
            return;
        }
        const keywords = element.dataset['keywords'];
        options.push({ value: element.value, label: element.label, disabled: element.disabled, ...(keywords ? { keywords } : {}) });
        if (element.hasAttribute('selected')) selected.push(element.value);
    });
    return { options, selected, emptyLabel };
}

/**
 * `<examc-select>`: a select with a search. Typing in the field filters a list of choices; picking one
 * shows it as a chip in the field, and clicking a chip removes it. With `multiple`, each pick adds a chip;
 * without, a pick replaces the chip and closes the list. It uses the page's Bootstrap and Font Awesome,
 * and works in forms like a native `<select>` (one value, unlike which nothing is selected at first).
 *
 * Choices: `<option>` children (`value`, text or `label`, `selected`, `disabled`, `data-keywords`), or the
 * `options` property (strings or SelectOption). Values that match no choice are kept, shown as they are.
 * An `<option value="">` isn't a choice: its label is the placeholder, when there's no `placeholder`.
 * Selection: the `value` property, an array of strings, in the order of the choices (at most one without
 * `multiple`: the last given). Setting it doesn't fire `change`.
 * Attributes: `multiple`, `name` (one form entry per value), `placeholder` (shown while nothing is selected),
 * `empty-text` (default "No match"), `max-results` (choices listed at once, default 50), `disabled`,
 * `required`, `aria-label` (when no `<label for>` names it), `ignore-separators` (the search ignores
 * spaces, underscores and dashes, so "co1" and "co-1" find "CO_1").
 * Events: `change` (bubbles), when the user adds or removes a value.
 * CSS: `--examc-select-max-height` (height of the list).
 *
 * Keys: arrows move in the list, Enter picks, Escape closes the list (not the dialog it's in),
 * Backspace in the empty field removes the last chip, Backspace / Delete on a chip removes it.
 */
export class SelectElement extends HTMLElement {
    public static readonly formAssociated = true;
    public static readonly observedAttributes = ['disabled', 'placeholder', 'multiple'];

    private readonly internals = this.attachInternals();
    private readonly uid = `examc-select-${++nextId}`;
    private parts: SelectParts | null = null;

    private choices: Choice[] = [];
    /** Index of each value in the choices: the order of the chips. */
    private order = new Map<string, number>();
    /** Normalized label, value and keywords of each choice, built on the first search. */
    private searchIndex: string[] | null = null;
    private selected = new Set<string>();
    /** The values selected by the markup, restored by a form reset. */
    private defaults: string[] = [];
    /** The choices listed, and the one Enter picks. */
    private results: Choice[] = [];
    private active = -1;
    private formDisabled = false;
    /** Set while the field is focused by the element itself, so the focus doesn't open the list. */
    private quietFocus = false;

    private readonly reposition = (event: Event): void => {
        if (event.target !== this.parts?.list) this.position(); // the list's own scrolling doesn't move it
    };

    /** Built on first connection, when the page's children are there. */
    public connectedCallback(): void {
        if (this.parts) return;

        // Set before the element was defined: own properties hiding the setters
        this.upgradeProperty('options');
        this.upgradeProperty('value');

        const declared = readOptionElements(this);
        if (declared.emptyLabel && !this.hasAttribute('placeholder')) this.setAttribute('placeholder', declared.emptyLabel);
        this.parts = render(this, this.uid);
        if (declared.options.length) this.setChoices(declared.options);
        if (declared.selected.length) this.selected = this.limit(declared.selected);
        this.defaults = [...this.selected];

        this.bind(this.parts);
        this.applyLabels(this.parts.input);
        this.applyDisabled();
        this.refresh();
    }

    public disconnectedCallback(): void {
        this.close();
    }

    public attributeChangedCallback(name: string): void {
        if (!this.parts) return;
        if (name === 'disabled') this.applyDisabled();
        else if (name === 'multiple') {
            // A single select keeps one value
            this.selected = this.limit(this.value);
            this.refresh();
        }
        else this.renderChips();
    }

    public formDisabledCallback(disabled: boolean): void {
        this.formDisabled = disabled;
        if (this.parts) this.applyDisabled();
    }

    public formResetCallback(): void {
        if (this.parts) this.parts.input.value = '';
        this.value = this.defaults;
    }

    // -----------------------------------------------------------------------
    // API
    // -----------------------------------------------------------------------

    public get options(): readonly SelectOption[] {
        return this.choices;
    }

    /** The choices, in the order they're listed (sort them first if needed). */
    public set options(options: readonly (string | SelectOption)[]) {
        this.setChoices(options.map(toChoice));
        this.refresh();
    }

    /** The selected values, in the order of the choices (values without a choice last). */
    public get value(): string[] {
        const rank = (value: string): number => this.order.get(value) ?? Number.MAX_SAFE_INTEGER;
        return [...this.selected].sort((a, b) => rank(a) - rank(b));
    }

    /** Selects these values, or the last one without `multiple` (doesn't fire `change`). */
    public set value(values: readonly string[]) {
        this.selected = this.limit(values);
        this.refresh();
    }

    /** Focuses the search field. */
    public override focus(options?: FocusOptions): void {
        if (this.parts) this.parts.input.focus(options);
        else super.focus(options);
    }

    // -----------------------------------------------------------------------
    // Internals: state
    // -----------------------------------------------------------------------

    private get isDisabled(): boolean {
        return this.formDisabled || this.hasAttribute('disabled');
    }

    private get isOpen(): boolean {
        return this.parts?.list.matches(':popover-open') ?? false;
    }

    private get multiple(): boolean {
        return this.hasAttribute('multiple');
    }

    /** The values a selection can hold: all of them with `multiple`, else the last one. */
    private limit(values: readonly string[]): Set<string> {
        const kept = values.filter((value) => value !== '');
        return new Set(this.multiple ? kept : kept.slice(-1));
    }

    private get maxResults(): number {
        return Number(this.getAttribute('max-results')) || DEFAULT_MAX_RESULTS;
    }

    private upgradeProperty(name: 'options' | 'value'): void {
        if (!Object.prototype.hasOwnProperty.call(this, name)) return;
        const value: unknown = Reflect.get(this, name);
        Reflect.deleteProperty(this, name);
        Reflect.set(this, name, value);
    }

    /** Keeps the first choice of each value. */
    private setChoices(choices: Choice[]): void {
        this.order = new Map();
        this.choices = [];
        for (const choice of choices) {
            if (this.order.has(choice.value)) continue;
            this.order.set(choice.value, this.choices.length);
            this.choices.push(choice);
        }
        this.searchIndex = null;
    }

    private labelOf(value: string): string {
        const index = this.order.get(value);
        return (index === undefined ? undefined : this.choices[index]?.label) ?? value;
    }

    /**
     * Picks a listed choice: a new chip, and the search starts over. A single select replaces its chip,
     * and closes the list: the choice is made.
     */
    private pick(index: number): void {
        const choice = this.results[index];
        if (!choice || choice.disabled || !this.parts) return;
        if (!this.multiple) {
            this.selected.clear();
            this.close();
        }
        this.selected.add(choice.value);
        this.parts.input.value = '';
        this.refresh();
        this.announce(`${choice.label} ${this.multiple ? 'added' : 'selected'}`);
        this.emitChange();
    }

    private removeValue(value: string): void {
        if (!this.selected.delete(value)) return;
        this.refresh();
        this.announce(`${this.labelOf(value)} removed`);
        this.emitChange();
    }

    /** Removes a chip's value: the list closes, and the focus goes back to the field without opening it. */
    private removeChip(chip: HTMLElement): void {
        this.close();
        this.removeValue(chip.dataset['value'] ?? '');
        this.quietFocus = true;
        this.parts?.input.focus(); // the focus event is dispatched right away, while quietFocus is set
        this.quietFocus = false;
    }

    private emitChange(): void {
        this.dispatchEvent(new Event('change', { bubbles: true }));
    }

    private announce(text: string): void {
        if (this.parts) this.parts.status.textContent = text;
    }

    /** Shows the selection, in the field, the list and the form. */
    private refresh(): void {
        if (!this.parts) return;
        this.renderChips();
        if (this.isOpen) {
            this.renderResults();
            this.position(); // the field may have grown or shrunk
        }
        this.updateForm();
    }

    private updateForm(): void {
        const name = this.getAttribute('name');
        const data = new FormData();
        if (name) for (const value of this.value) data.append(name, value);
        this.internals.setFormValue(data);

        const missing = this.hasAttribute('required') && this.selected.size === 0;
        this.internals.setValidity(
            missing ? { valueMissing: true } : {},
            missing ? 'Please select at least one item.' : '',
            this.parts?.input,
        );
    }

    // -----------------------------------------------------------------------
    // Internals: rendering
    // -----------------------------------------------------------------------

    private renderChips(): void {
        if (!this.parts) return;
        const disabled = this.isDisabled;
        this.parts.chips.replaceChildren(...this.value.map((value) => chipNode(value, this.labelOf(value), disabled, !this.multiple)));
        this.parts.input.placeholder = this.selected.size ? '' : this.getAttribute('placeholder') ?? '';
        this.syncSearching();
    }

    /** Lists the choices matching the search, not selected yet; the first one is active. */
    private renderResults(): void {
        if (!this.parts) return;
        const ignoreSeparators = this.hasAttribute('ignore-separators');
        const key = (text: string): string => ignoreSeparators ? normalize(text).replace(SEPARATORS, '') : normalize(text);
        const needle = key(this.parts.input.value.trim());
        // Without separators, a search can't run from the label into the value: they're kept apart by a line break
        const index = this.searchIndex ??= this.choices.map((choice) =>
            [choice.label, choice.value, choice.keywords ?? ''].map(key).join(ignoreSeparators ? '\n' : ' '));

        const matches = this.choices.filter((choice, i) =>
            !this.selected.has(choice.value) && (!needle || index[i]?.includes(needle)));
        const max = this.maxResults;
        this.results = matches.slice(0, max);

        const nodes = this.results.map((choice, i) => optionNode(this.optionId(i), choice, i));
        if (!matches.length) nodes.push(noteNode(this.getAttribute('empty-text') || 'No match'));
        else if (matches.length > max) nodes.push(noteNode(`${matches.length - max} more: type to narrow the search`));
        this.parts.list.replaceChildren(...nodes);

        this.active = -1;
        this.setActive(this.results.findIndex((choice) => !choice.disabled));
    }

    private optionId(index: number): string {
        return `${this.uid}-option-${index}`;
    }

    private setActive(index: number): void {
        if (!this.parts) return;
        const { list, input } = this.parts;
        const previous = list.children[this.active];
        previous?.classList.remove('active');
        previous?.setAttribute('aria-selected', 'false');

        this.active = index;
        const node = index >= 0 ? list.children[index] : undefined;
        if (!node) {
            input.removeAttribute('aria-activedescendant');
            return;
        }
        node.classList.add('active');
        node.setAttribute('aria-selected', 'true');
        node.scrollIntoView({ block: 'nearest' });
        input.setAttribute('aria-activedescendant', node.id);
    }

    /** Moves to the next (1) or previous (-1) choice that can be picked, going round. */
    private moveActive(step: 1 | -1): void {
        const count = this.results.length;
        let index = this.active;
        for (let tries = 0; tries < count; tries++) {
            index = index < 0 ? (step > 0 ? 0 : count - 1) : (index + step + count) % count;
            if (!this.results[index]?.disabled) {
                this.setActive(index);
                return;
            }
        }
    }

    // -----------------------------------------------------------------------
    // Internals: list
    // -----------------------------------------------------------------------

    private open(): void {
        if (!this.parts || this.isOpen || this.isDisabled) return;
        this.parts.list.showPopover();
        this.parts.input.setAttribute('aria-expanded', 'true');
        this.renderResults();
        this.position();
        window.addEventListener('scroll', this.reposition, { capture: true, passive: true });
        window.addEventListener('resize', this.reposition, { passive: true });
    }

    private close(): void {
        window.removeEventListener('scroll', this.reposition, { capture: true });
        window.removeEventListener('resize', this.reposition);
        if (!this.parts) return;
        const { list, input } = this.parts;
        if (list.matches(':popover-open')) list.hidePopover();
        input.setAttribute('aria-expanded', 'false');
        input.removeAttribute('aria-activedescendant');
        list.replaceChildren(); // frees the items
        this.results = [];
        this.active = -1;

        // A single select closed without a pick: its chip shows again, instead of the search
        if (!this.multiple && input.value) {
            input.value = '';
            this.syncSearching();
        }
    }

    /** Marks the field while it has a search (a single select then shows the search instead of its chip). */
    private syncSearching(): void {
        if (this.parts) this.parts.control.classList.toggle('searching', this.parts.input.value !== '');
    }

    /** Puts the list under the field, or above it when there's more room there; closes it once the field is out of view. */
    private position(): void {
        if (!this.parts || !this.isOpen) return;
        const { control, list } = this.parts;
        const anchor = control.getBoundingClientRect();
        if (anchor.bottom < 0 || anchor.top > window.innerHeight) {
            this.close();
            return;
        }

        list.style.left = `${anchor.left}px`;
        list.style.width = `${anchor.width}px`;
        const height = list.offsetHeight;
        const below = window.innerHeight - anchor.bottom - LIST_GAP;
        const above = anchor.top - LIST_GAP;
        const top = height > below && above > below ? anchor.top - LIST_GAP - height : anchor.bottom + LIST_GAP;
        list.style.top = `${Math.max(0, top)}px`;
    }

    // -----------------------------------------------------------------------
    // Internals: events
    // -----------------------------------------------------------------------

    private bind({ input, list, chips }: SelectParts): void {
        this.addEventListener('click', (event) => this.handleClick(event));
        this.addEventListener('focusout', (event) => {
            if (!this.contains(event.relatedTarget as Node | null)) this.close();
        });

        input.addEventListener('focus', () => {
            if (!this.quietFocus) this.open();
        });
        input.addEventListener('input', () => {
            this.syncSearching();
            if (!this.isOpen) return this.open();
            this.renderResults();
            this.position();
        });
        input.addEventListener('keydown', (event) => this.handleInputKey(event, input));

        list.addEventListener('mousedown', (event) => event.preventDefault()); // keeps the focus in the field

        chips.addEventListener('keydown', (event) => {
            const chip = (event.target as Element).closest<HTMLElement>('.examc-select-chip');
            if (!chip || (event.key !== 'Backspace' && event.key !== 'Delete')) return;
            event.preventDefault();
            this.removeChip(chip);
        });
    }

    private handleClick(event: MouseEvent): void {
        if (!this.parts || this.isDisabled) return;
        const target = event.target as Element;

        // A chip removes its value, except a single select's: only its cross does (the rest opens the list)
        const chip = target.closest<HTMLElement>('.examc-select-chip');
        if (chip && (this.multiple || target.closest('.examc-select-remove'))) {
            this.removeChip(chip);
            return;
        }

        const option = target.closest<HTMLElement>('.examc-select-option');
        if (option) {
            this.pick(Number(option.dataset['index']));
            return;
        }

        // The field's padding, a <label for>, or the input after Escape closed the list
        if (target !== this.parts.input) this.parts.input.focus();
        this.open();
    }

    private handleInputKey(event: KeyboardEvent, input: HTMLInputElement): void {
        switch (event.key) {
            case 'ArrowDown':
            case 'ArrowUp':
                event.preventDefault();
                if (this.isOpen) this.moveActive(event.key === 'ArrowDown' ? 1 : -1);
                else this.open();
                break;
            case 'Enter':
                if (!this.isOpen) return;
                event.preventDefault(); // picks rather than submitting the form
                if (this.active >= 0) this.pick(this.active);
                break;
            case 'Escape':
                if (!this.isOpen) return;
                event.preventDefault();
                event.stopPropagation(); // closes the list, not the dialog it's in
                this.close();
                break;
            case 'Backspace': {
                const last = input.value === '' ? this.value.at(-1) : undefined;
                if (last === undefined) return;
                event.preventDefault();
                this.removeValue(last);
                break;
            }
        }
    }

    private applyDisabled(): void {
        if (!this.parts) return;
        const disabled = this.isDisabled;
        this.parts.input.disabled = disabled;
        this.parts.control.classList.toggle('disabled', disabled);
        this.parts.chips.querySelectorAll('button').forEach((chip) => { chip.disabled = disabled; });
        if (disabled) this.close();
    }

    /**
     * Names the search field after the `<label for>` of the element, or its aria-label, and describes it
     * with its aria-describedby (e.g. Django's help text).
     */
    private applyLabels(input: HTMLInputElement): void {
        // Its labels: a <label for> its id, or the <label> it's in. Not internals.labels: Firefox resolves every
        // label of the page for it, and warns about each one with an empty "for"
        const labels = [
            ...(this.id ? document.querySelectorAll<HTMLLabelElement>(`label[for="${CSS.escape(this.id)}"]`) : []),
            ...(this.closest('label') ? [this.closest('label')!] : []),
        ];
        const ids = labels.map((label, index) => (label.id ||= `${this.uid}-label-${index}`));
        if (ids.length) input.setAttribute('aria-labelledby', ids.join(' '));

        for (const name of ['aria-label', 'aria-describedby']) {
            const value = this.getAttribute(name);
            if (value) input.setAttribute(name, value);
        }
    }
}
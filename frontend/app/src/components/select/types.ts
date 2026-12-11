/** A choice of an `<examc-select>`. */
export interface SelectOption {
    value: string;
    /** Shown in the list and on the chip. Default: the value. */
    label?: string;
    /** Extra text the search matches but doesn't show (e.g. an id or an email). */
    keywords?: string;
    /** Shown in the list, but can't be picked. */
    disabled?: boolean;
}

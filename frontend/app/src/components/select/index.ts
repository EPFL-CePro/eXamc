/**
 * `<examc-select>`: importing this module registers the element.
 * See SelectElement for its attributes, properties and events.
 */
import './main.scss';

import { SelectElement } from './select-element.ts';

export { SelectElement };
export type { SelectOption } from './types.ts';

declare global {
    interface HTMLElementTagNameMap {
        'examc-select': SelectElement;
    }
}

if (!customElements.get('examc-select')) customElements.define('examc-select', SelectElement);

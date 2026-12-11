export const EXCEPTION_MESSAGE_CONTACT_SUPPORT = " If you don't know what this means, please contact CEPro's eXamc team for support and include this message in your request.";

export class ExamcError extends Error {
    /** Store multiple error messages in a single Error */
    messages: string[];


    constructor(messages: string[]) {
        super();
        this.messages = messages;

        Object.setPrototypeOf(this, ExamcError.prototype);
    }
};

/**
 * Verify that any given value is of the type ExamcError
 * @param value
 * @returns asserts that value is an instance of ExamcError
 */
export function isExamcError(value: unknown): value is ExamcError {
    return value instanceof ExamcError;
}

/**
 * What to show the user for an error: an eXamc error's messages (without the line asking to contact support),
 * another error's message, or `fallback`.
 */
export function errorText(error: unknown, fallback: string): string {
    if (isExamcError(error)) {
        return error.messages.filter((message) => message !== EXCEPTION_MESSAGE_CONTACT_SUPPORT).join(' ') || fallback;
    }
    const { detail, message } = (error ?? {}) as { detail?: unknown; message?: unknown };
    return String(detail || message || fallback);
}

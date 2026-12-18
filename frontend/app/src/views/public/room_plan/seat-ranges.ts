/**
 * The seat range of each room, as the server computes it (seat_ranges() in rooms_plans_views.py):
 * plan-previews.ts uses it to know which plans changed before asking the server to redraw them.
 * Keep both in step.
 */

/** First and last number of a room; empty when last < first. */
export type SeatRange = [first: number, last: number];

export interface RangeSettings {
    /** "continuous" or "special" (the special file's labels). */
    numbering: string;
    /** "fill" (rooms in order) or "spread" (rooms evenly). */
    filling: string;
    /** Empty: 1. */
    firstSeat: number | null;
    /** Empty: every seat. */
    lastSeat: number | null;
    /** Rows of the special file, one per seat, labelled or not (special numbering only). */
    specialCount: number | null;
}

/** Thrown with the server's message, for settings that can't give seat maps. */
export class SeatRangeError extends Error {}

type Shares = (seatCounts: number[], first: number, last: number) => SeatRange[];

/** Numbers shared in proportion to the rooms' sizes (largest remainders), like calculate_seat_numbers(). */
const spread: Shares = (seatCounts, first, last) => {
    const totalSeats = seatCounts.reduce((sum, count) => sum + count, 0);
    if (totalSeats === 0) throw new SeatRangeError("The selected rooms have no seats");
    if (last < first) throw new SeatRangeError("The last seat number can't be smaller than the first seat number.");

    const numbers = Math.min(last - first + 1, totalSeats);
    const shares = seatCounts.map((count) => (count * numbers) / totalSeats);
    const sizes = shares.map(Math.floor);

    // Stable sort: equal remainders keep the rooms' order, like Python's sorted(reverse=True)
    const byRemainder = shares
        .map((share, index) => ({ index, remainder: share - (sizes[index] ?? 0) }))
        .sort((a, b) => b.remainder - a.remainder);
    const leftOver = numbers - sizes.reduce((sum, size) => sum + size, 0);
    for (const { index } of byRemainder.slice(0, leftOver)) {
        sizes[index] = (sizes[index] ?? 0) + 1;
    }

    let next = first;
    return sizes.map((size) => {
        const range: SeatRange = [next, next + size - 1];
        next += size;
        return range;
    });
};

/** Each room filled before the next one, like fill_rooms_in_order(). */
const inOrder: Shares = (seatCounts, first, last) => {
    if (last < first) throw new SeatRangeError("The last seat number can't be smaller than the first seat number.");

    const needed = last - first + 1;
    const available = seatCounts.reduce((sum, count) => sum + count, 0);
    if (needed > available) {
        throw new SeatRangeError(
            `${needed} seat numbers don't fit in the ${available} seats of the selected rooms. ` +
                "Select more rooms or lower the last seat number.",
        );
    }

    let current = first;
    return seatCounts.map((count) => {
        const roomLast = Math.min(current + count - 1, last);
        const range: SeatRange = [current, roomLast];
        current = roomLast + 1;
        return range;
    });
};

/**
 * One range per room, in the order of `seatCounts`. With special numbering, the ranges are positions
 * in the special file. Throws a SeatRangeError for impossible settings.
 */
export function seatRanges(seatCounts: number[], settings: RangeSettings): SeatRange[] {
    const share = settings.filling === "fill" ? inOrder : spread;

    if (settings.numbering === "special") {
        const count = settings.specialCount;
        if (count === null) {
            throw new SeatRangeError("Special numbering needs a special numbering CSV file. Upload one and try again.");
        }
        if (count === 0) throw new SeatRangeError("The special numbering file has no labels.");
        const available = seatCounts.reduce((sum, seats) => sum + seats, 0);
        if (count > available) {
            throw new SeatRangeError(
                `The ${count} rows of the special numbering file don't fit in the ${available} seats ` +
                    "of the selected rooms. Select more rooms.",
            );
        }
        return share(seatCounts, 1, count);
    }

    const first = settings.firstSeat ?? 1;
    const last = settings.lastSeat ?? first + seatCounts.reduce((sum, seats) => sum + seats, 0) - 1;
    return share(seatCounts, first, last);
}

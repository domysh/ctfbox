const UNITS: [string, number][] = [
    ["days", 86400],
    ["h", 3600],
    ["m", 60],
    ["s", 1],
];

/** A length of time in words: "1 h, 30 m". */
export const secondDurationToString = (seconds: number): string => {
    // Under a second there is no whole unit to show.
    if (seconds < 1)
        return seconds > 0 ? `${Math.round(seconds * 1000)} ms` : "0 s";
    const parts: string[] = [];
    let rest = Math.floor(seconds);
    for (const [name, size] of UNITS) {
        const amount = Math.floor(rest / size);
        rest %= size;
        if (amount > 0) parts.push(`${amount} ${name}`);
    }
    return parts.join(", ");
};

/** A moment in the local time zone: "24/12/2026, 15:30:00". */
export const formatDate = (date: string): string =>
    new Date(date).toLocaleString("en-GB");

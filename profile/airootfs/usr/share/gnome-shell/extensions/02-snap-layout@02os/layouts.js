const EDGE_EPS = 1e-6;

export const SNAP_LAYOUTS = Object.freeze([
    Object.freeze({
        id: 'halves',
        label: 'Halves (50 / 50)',
        zones: Object.freeze([
            Object.freeze({ id: 'left', label: 'Left half', x: 0, y: 0, w: 0.5, h: 1 }),
            Object.freeze({ id: 'right', label: 'Right half', x: 0.5, y: 0, w: 0.5, h: 1 }),
        ]),
    }),
    Object.freeze({
        id: 'wide-left',
        label: 'Wide Left (66 / 34)',
        zones: Object.freeze([
            Object.freeze({ id: 'main', label: 'Wide left', x: 0, y: 0, w: 2 / 3, h: 1 }),
            Object.freeze({ id: 'side', label: 'Narrow right', x: 2 / 3, y: 0, w: 1 / 3, h: 1 }),
        ]),
    }),
    Object.freeze({
        id: 'thirds',
        label: 'Thirds (33 / 33 / 33)',
        zones: Object.freeze([
            Object.freeze({ id: 'left', label: 'Left third', x: 0, y: 0, w: 1 / 3, h: 1 }),
            Object.freeze({ id: 'center', label: 'Center third', x: 1 / 3, y: 0, w: 1 / 3, h: 1 }),
            Object.freeze({ id: 'right', label: 'Right third', x: 2 / 3, y: 0, w: 1 / 3, h: 1 }),
        ]),
    }),
    Object.freeze({
        id: 'main-stack',
        label: 'Main + Stack',
        zones: Object.freeze([
            Object.freeze({ id: 'main', label: 'Left half', x: 0, y: 0, w: 0.5, h: 1 }),
            Object.freeze({ id: 'top-right', label: 'Top right', x: 0.5, y: 0, w: 0.5, h: 0.5 }),
            Object.freeze({ id: 'bottom-right', label: 'Bottom right', x: 0.5, y: 0.5, w: 0.5, h: 0.5 }),
        ]),
    }),
    Object.freeze({
        id: 'quarters',
        label: 'Quarters (2 × 2)',
        zones: Object.freeze([
            Object.freeze({ id: 'top-left', label: 'Top left', x: 0, y: 0, w: 0.5, h: 0.5 }),
            Object.freeze({ id: 'top-right', label: 'Top right', x: 0.5, y: 0, w: 0.5, h: 0.5 }),
            Object.freeze({ id: 'bottom-left', label: 'Bottom left', x: 0, y: 0.5, w: 0.5, h: 0.5 }),
            Object.freeze({ id: 'bottom-right', label: 'Bottom right', x: 0.5, y: 0.5, w: 0.5, h: 0.5 }),
        ]),
    }),
    Object.freeze({
        id: 'center-focus',
        label: 'Center Focus (25 / 50 / 25)',
        zones: Object.freeze([
            Object.freeze({ id: 'left', label: 'Left column', x: 0, y: 0, w: 0.25, h: 1 }),
            Object.freeze({ id: 'center', label: 'Center stage', x: 0.25, y: 0, w: 0.5, h: 1 }),
            Object.freeze({ id: 'right', label: 'Right column', x: 0.75, y: 0, w: 0.25, h: 1 }),
        ]),
    }),
]);

function clamp01(value) {
    const num = Number(value);
    if (!Number.isFinite(num))
        return 0;
    return Math.max(0, Math.min(1, num));
}

/**
 * Compute an integer target window rectangle for a normalized zone within workArea.
 * Uses outer gap `gap` on outer edges and exact inner gap `gap` between adjacent zones.
 */
export function computeZoneRect(workArea, zone, gap = 0) {
    const wx = Math.round(Number(workArea?.x) || 0);
    const wy = Math.round(Number(workArea?.y) || 0);
    const ww = Math.max(0, Math.round(Number(workArea?.width) || 0));
    const wh = Math.max(0, Math.round(Number(workArea?.height) || 0));

    if (ww === 0 || wh === 0 || !zone)
        return { x: wx, y: wy, width: 0, height: 0 };

    const zx = clamp01(zone.x);
    const zy = clamp01(zone.y);
    const zx2 = clamp01(zx + Math.max(0, Number(zone.w) || 0));
    const zy2 = clamp01(zy + Math.max(0, Number(zone.h) || 0));

    const requestedGap = Number.isFinite(Number(gap)) ? Math.max(0, Math.round(Number(gap))) : 0;
    const g = Math.min(requestedGap, Math.floor(ww / 4), Math.floor(wh / 4));

    const rawLeft = wx + Math.round(zx * ww);
    const rawRight = wx + Math.round(zx2 * ww);
    const rawTop = wy + Math.round(zy * wh);
    const rawBottom = wy + Math.round(zy2 * wh);

    const padLeft = zx <= EDGE_EPS ? g : Math.ceil(g / 2);
    const padRight = zx2 >= 1 - EDGE_EPS ? g : Math.floor(g / 2);
    const padTop = zy <= EDGE_EPS ? g : Math.ceil(g / 2);
    const padBottom = zy2 >= 1 - EDGE_EPS ? g : Math.floor(g / 2);

    const left = Math.min(wx + ww, rawLeft + padLeft);
    const right = Math.max(left, Math.min(wx + ww, rawRight - padRight));
    const top = Math.min(wy + wh, rawTop + padTop);
    const bottom = Math.max(top, Math.min(wy + wh, rawBottom - padBottom));

    return {
        x: left,
        y: top,
        width: Math.max(0, right - left),
        height: Math.max(0, bottom - top),
    };
}

/**
 * Returns true if the pointer lies in the top-center trigger band (middle 60% width).
 */
export function isInTopTrigger(pointerX, pointerY, monitor, topInset = 0, triggerHeight = 44) {
    if (!monitor || monitor.width <= 0 || monitor.height <= 0)
        return false;
    const minX = monitor.x + monitor.width * 0.2;
    const maxX = monitor.x + monitor.width * 0.8;
    const minY = monitor.y;
    const maxY = monitor.y + Math.max(0, topInset) + Math.max(1, triggerHeight);
    return pointerX >= minX && pointerX <= maxX && pointerY >= minY && pointerY <= maxY;
}

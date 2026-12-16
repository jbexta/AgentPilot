"""Pixel operations of the image studio, on RGBA uint8 numpy arrays with
straight alpha. Functions return new arrays and never edit their inputs."""
from bisect import bisect_left, bisect_right

import numpy as np
from PIL import Image, ImageFilter


def paint(base: np.ndarray, alpha: np.ndarray, source) -> np.ndarray:
    """`base` with `source` painted over it through `alpha` (0-1 floats).
    `source` is an (r, g, b, ...) colour or an RGBA array whose own alpha
    also applies."""
    if isinstance(source, np.ndarray):
        src_rgb = source[..., :3].astype(np.float32) / 255
        src_a = alpha * (source[..., 3] / np.float32(255))
    else:
        src_rgb = np.array(source[:3], np.float32) / 255
        src_a = alpha
    dst = base.astype(np.float32) / 255
    dst_a = dst[..., 3]
    out_a = src_a + dst_a * (1 - src_a)
    rgb = (src_rgb * src_a[..., None] + dst[..., :3] * (dst_a * (1 - src_a))[..., None]) \
        / np.maximum(out_a, 1e-6)[..., None]
    out = np.empty_like(base)
    out[..., :3] = np.clip(rgb * 255 + 0.5, 0, 255)
    out[..., 3] = np.clip(out_a * 255 + 0.5, 0, 255)
    return out


def erase(base: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    out = base.copy()
    out[..., 3] = (base[..., 3] * (1 - alpha) + 0.5).astype(np.uint8)
    return out


def mix(base: np.ndarray, target: np.ndarray, alpha) -> np.ndarray:
    """Blend from `base` towards `target` by `alpha` (0-1 floats, or None
    for all of `target`)."""
    if alpha is None:
        return target
    a = alpha[..., None]
    return (base * (1 - a) + target * a + 0.5).astype(np.uint8)


def dab(radius: float, hardness: float, cx: float, cy: float, x0: int, y0: int, width: int, height: int):
    """Coverage (0-1) of a round brush dab centred at (cx, cy), over the
    region whose top-left is (x0, y0)."""
    ys = (np.arange(y0, y0 + height, dtype=np.float32) + 0.5 - cy)[:, None]
    xs = (np.arange(x0, x0 + width, dtype=np.float32) + 0.5 - cx)[None, :]
    distance = np.sqrt(xs * xs + ys * ys)
    falloff = max(radius * (1 - hardness), 1.0)
    alpha = np.clip((radius + 0.5 - distance) / falloff, 0, 1)
    if hardness < 1:
        alpha = alpha * alpha * (3 - 2 * alpha)
    return alpha


# ---------- regions ----------
def similar_mask(pixels: np.ndarray, color, tolerance: int) -> np.ndarray:
    """Pixels whose channels are all within `tolerance` of `color`."""
    diff = np.abs(pixels.astype(np.int16) - np.array(color, np.int16))
    return diff.max(axis=2) <= tolerance


def flood_region(mask: np.ndarray, x: int, y: int) -> np.ndarray:
    """The 4-connected area of True values in `mask` containing (x, y)."""
    height, width = mask.shape
    region = np.zeros_like(mask)
    if not (0 <= x < width and 0 <= y < height) or not mask[y, x]:
        return region

    # Runs of True per row, as [start, end) lists
    steps = np.diff(np.pad(mask, ((0, 0), (1, 1))).view(np.int8), axis=1)
    run_rows, run_starts = np.nonzero(steps == 1)
    run_ends = np.nonzero(steps == -1)[1]
    row_bounds = np.searchsorted(run_rows, np.arange(height + 1)).tolist()
    starts, ends = run_starts.tolist(), run_ends.tolist()

    visited = bytearray(len(starts))
    first = bisect_right(starts, x, row_bounds[y], row_bounds[y + 1]) - 1
    visited[first] = 1
    stack = [(y, first)]
    fill_rows, fill_runs = [], []
    while stack:
        row, run = stack.pop()
        fill_rows.append(row)
        fill_runs.append(run)
        left, right = starts[run], ends[run]
        for other in (row - 1, row + 1):
            if not 0 <= other < height:
                continue
            lo, hi = row_bounds[other], row_bounds[other + 1]
            # Runs on the other row overlapping [left, right)
            first_run = bisect_right(ends, left, lo, hi)
            last_run = bisect_left(starts, right, lo, hi)
            for neighbour in range(first_run, last_run):
                if not visited[neighbour]:
                    visited[neighbour] = 1
                    stack.append((other, neighbour))

    runs = np.array(fill_runs)
    rows = np.array(fill_rows)
    delta = np.zeros((height, width + 1), np.int32)
    np.add.at(delta, (rows, run_starts[runs]), 1)
    np.add.at(delta, (rows, run_ends[runs]), -1)
    return np.cumsum(delta, axis=1)[:, :width] > 0


def feather(mask: np.ndarray, radius: float) -> np.ndarray:
    if radius <= 0:
        return mask
    return np.array(Image.fromarray(mask, 'L').filter(ImageFilter.GaussianBlur(radius)))


def gradient(width: int, height: int, start, end, radial: bool, colors) -> np.ndarray:
    """A width x height RGBA gradient from `start` to `end` (document points)
    between two RGBA colours."""
    ys = np.arange(height, dtype=np.float32)[:, None] + 0.5
    xs = np.arange(width, dtype=np.float32)[None, :] + 0.5
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = max((dx * dx + dy * dy) ** 0.5, 1e-6)
    if radial:
        t = np.sqrt((xs - start[0]) ** 2 + (ys - start[1]) ** 2) / length
    else:
        t = ((xs - start[0]) * dx + (ys - start[1]) * dy) / (length * length)
    t = np.clip(t, 0, 1)[..., None]
    first, second = (np.array(c, np.float32) for c in colors)
    # Interpolate premultiplied colours so fades to transparent keep their hue
    first_p = np.append(first[:3] * first[3] / 255, first[3])
    second_p = np.append(second[:3] * second[3] / 255, second[3])
    out_p = first_p * (1 - t) + second_p * t
    alpha = out_p[..., 3:]
    rgb = out_p[..., :3] * 255 / np.maximum(alpha, 1e-6)
    return np.clip(np.concatenate([rgb, alpha], axis=2) + 0.5, 0, 255).astype(np.uint8)


# ---------- adjustments ----------
def apply_lut(pixels: np.ndarray, lut) -> np.ndarray:
    """Map RGB through a 256-entry table, or one table per channel."""
    lut = np.clip(np.asarray(lut, np.float32) + 0.5, 0, 255).astype(np.uint8)
    out = pixels.copy()
    for channel in range(3):
        out[..., channel] = (lut[channel] if lut.ndim == 2 else lut)[pixels[..., channel]]
    return out


def brightness_contrast(pixels, brightness: int, contrast: int):
    """Brightness -150 to 150 and contrast -50 to 100, as in Photoshop."""
    values = np.arange(256, dtype=np.float32)
    values = values + brightness / 300 * (255 - values if brightness > 0 else values)
    factor = (100 + contrast) / 100 if contrast <= 0 else 1 + contrast / 50
    return apply_lut(pixels, (values - 127.5) * factor + 127.5)


def levels_lut(in_black: int, gamma: float, in_white: int, out_black: int, out_white: int):
    values = np.arange(256, dtype=np.float32)
    values = np.clip((values - in_black) / max(in_white - in_black, 1), 0, 1)
    return values ** (1 / max(gamma, 0.01)) * (out_white - out_black) + out_black


def levels(pixels, channel: int, in_black, gamma, in_white, out_black, out_white):
    """Levels on all channels (channel -1) or one of R, G, B (0-2)."""
    lut = levels_lut(in_black, gamma, in_white, out_black, out_white)
    if channel < 0:
        return apply_lut(pixels, lut)
    luts = np.tile(np.arange(256, dtype=np.float32), (3, 1))
    luts[channel] = lut
    return apply_lut(pixels, luts)


def rgb_to_hsv(rgb: np.ndarray):
    """Hue (0-1), saturation and value of float RGB (0-1)."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    high = rgb.max(axis=-1)
    low = rgb.min(axis=-1)
    delta = high - low
    safe = np.where(delta > 0, delta, 1)
    hue = np.where(high == r, (g - b) / safe % 6,
                   np.where(high == g, (b - r) / safe + 2, (r - g) / safe + 4)) / 6
    hue = np.where(delta > 0, hue, 0)
    saturation = np.where(high > 0, delta / np.where(high > 0, high, 1), 0)
    return hue, saturation, high


def hsv_to_rgb(hue, saturation, value):
    i = np.floor(hue * 6).astype(np.int32) % 6
    f = hue * 6 - np.floor(hue * 6)
    p = value * (1 - saturation)
    q = value * (1 - saturation * f)
    t = value * (1 - saturation * (1 - f))
    choices = [
        np.stack(c, axis=-1) for c in
        ((value, t, p), (q, value, p), (p, value, t), (p, q, value), (t, p, value), (value, p, q))
    ]
    return np.choose(i[..., None], choices)


def hue_saturation(pixels, hue: int, saturation: int, lightness: int):
    """Hue -180 to 180, saturation and lightness -100 to 100."""
    rgb = pixels[..., :3].astype(np.float32) / 255
    if hue or saturation:
        h, s, v = rgb_to_hsv(rgb)
        h = (h + hue / 360) % 1
        s = np.clip(s * (1 + saturation / 100) if saturation <= 0
                    else s + (1 - s) * s * saturation / 100 * 2, 0, 1)
        rgb = hsv_to_rgb(h, s, v)
    if lightness > 0:
        rgb = rgb + (1 - rgb) * lightness / 100
    elif lightness < 0:
        rgb = rgb * (1 + lightness / 100)
    out = pixels.copy()
    out[..., :3] = np.clip(rgb * 255 + 0.5, 0, 255)
    return out


def luminance(pixels) -> np.ndarray:
    return pixels[..., 0] * 0.299 + pixels[..., 1] * 0.587 + pixels[..., 2] * 0.114


def desaturate(pixels):
    out = pixels.copy()
    out[..., :3] = (luminance(pixels.astype(np.float32)) + 0.5).astype(np.uint8)[..., None]
    return out


def invert(pixels):
    out = pixels.copy()
    out[..., :3] = 255 - pixels[..., :3]
    return out


def color_balance(pixels, shifts: dict):
    """Shift colours per tonal range. `shifts` maps 'shadows', 'midtones' and
    'highlights' to (cyan-red, magenta-green, yellow-blue) values -100 to 100."""
    rgb = pixels[..., :3].astype(np.float32)
    light = luminance(rgb)[..., None] / 255
    weights = {
        'shadows': np.clip(1 - light / 0.5, 0, 1),
        'midtones': np.clip(1 - np.abs(light - 0.5) / 0.5, 0, 1),
        'highlights': np.clip((light - 0.5) / 0.5, 0, 1),
    }
    for tone, values in shifts.items():
        if any(values):
            rgb = rgb + weights[tone] * np.array(values, np.float32) * 0.6
    out = pixels.copy()
    out[..., :3] = np.clip(rgb + 0.5, 0, 255)
    return out


def curve_lut(points) -> np.ndarray:
    """A 256-entry table through (input, output) points, monotone cubic
    between them (Fritsch-Carlson) and flat beyond the end points."""
    points = sorted(points)
    xs = np.array([p[0] for p in points], np.float64)
    ys = np.array([p[1] for p in points], np.float64)
    if len(xs) == 1:
        return np.full(256, ys[0], np.float32)
    h = np.diff(xs)
    h[h == 0] = 1e-6
    slopes = np.diff(ys) / h
    tangents = np.empty_like(xs)
    tangents[0], tangents[-1] = slopes[0], slopes[-1]
    for i in range(1, len(xs) - 1):
        tangents[i] = 0 if slopes[i - 1] * slopes[i] <= 0 else (slopes[i - 1] + slopes[i]) / 2
    for i, slope in enumerate(slopes):
        if slope == 0:
            tangents[i] = tangents[i + 1] = 0
            continue
        a, b = tangents[i] / slope, tangents[i + 1] / slope
        norm = a * a + b * b
        if norm > 9:
            scale = 3 / norm ** 0.5
            tangents[i], tangents[i + 1] = scale * a * slope, scale * b * slope
    values = np.arange(256, dtype=np.float64)
    segment = np.clip(np.searchsorted(xs, values, side='right') - 1, 0, len(xs) - 2)
    x0, dx = xs[segment], h[segment]
    t = np.clip((values - x0) / dx, 0, 1)
    t2, t3 = t * t, t * t * t
    out = ((2 * t3 - 3 * t2 + 1) * ys[segment] + (t3 - 2 * t2 + t) * dx * tangents[segment]
           + (-2 * t3 + 3 * t2) * ys[segment + 1] + (t3 - t2) * dx * tangents[segment + 1])
    out = np.where(values < xs[0], ys[0], np.where(values > xs[-1], ys[-1], out))
    return np.clip(out, 0, 255).astype(np.float32)


def curves(pixels, channel_points: dict):
    """Curves per channel: `channel_points` maps -1 (RGB), 0, 1, 2 to points."""
    luts = np.tile(np.arange(256, dtype=np.float32), (3, 1))
    for channel in (0, 1, 2):
        if channel in channel_points:
            luts[channel] = curve_lut(channel_points[channel])
    if -1 in channel_points:
        master = curve_lut(channel_points[-1])
        luts = master[np.clip(luts + 0.5, 0, 255).astype(np.uint8)]
    return apply_lut(pixels, luts)


# ---------- filters ----------
def pil_filter(pixels, image_filter):
    """Apply a PIL filter to premultiplied pixels, so transparent pixels
    don't bleed their colour."""
    image = Image.fromarray(pixels, 'RGBA').convert('RGBa').filter(image_filter)
    return np.array(image.convert('RGBA'))


def gaussian_blur(pixels, radius: float):
    return pixels if radius <= 0 else pil_filter(pixels, ImageFilter.GaussianBlur(radius))


def unsharp_mask(pixels, amount: int, radius: float, threshold: int):
    image = Image.fromarray(pixels, 'RGBA')
    sharpened = np.array(image.convert('RGB').filter(
        ImageFilter.UnsharpMask(radius=radius, percent=amount, threshold=threshold)))
    out = pixels.copy()
    out[..., :3] = sharpened
    return out


def add_noise(pixels, amount: float, gaussian: bool, monochromatic: bool, seed: int = 0):
    """Add noise of up to `amount` percent of the range."""
    rng = np.random.default_rng(seed)
    shape = pixels.shape[:2] + ((1,) if monochromatic else (3,))
    scale = amount / 100 * 255
    noise = rng.normal(0, scale / 2, shape) if gaussian else rng.uniform(-scale, scale, shape)
    out = pixels.copy()
    out[..., :3] = np.clip(pixels[..., :3] + noise, 0, 255)
    return out


def exposure(pixels, amount: float):
    """Lighten (amount > 0) or darken the midtones, for dodge and burn."""
    gamma = 1 / (1 + amount) if amount > 0 else 1 - amount
    return apply_lut(pixels, (np.arange(256, dtype=np.float32) / 255) ** gamma * 255)

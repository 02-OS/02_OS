"""Draw the 02_OS unified-kernel splash.

systemd-stub shows a BMP before Plymouth. The bitmap uses the same near-white
field as the 02-zero-portal Plymouth theme so the handoff stays one brand.
"""

from pathlib import Path


WIDTH = 640
HEIGHT = 360
BACKGROUND = (249, 249, 247)
INK = (22, 22, 22)

# 5x7 glyphs, row-major, '#' is ink. The splash spells 02_OS.
GLYPHS = {
    "0": (
        ".###.",
        "#...#",
        "#..##",
        "#.#.#",
        "##..#",
        "#...#",
        ".###.",
    ),
    "2": (
        "####.",
        "....#",
        "....#",
        ".###.",
        "#....",
        "#....",
        "#####",
    ),
    "_": (
        ".....",
        ".....",
        ".....",
        ".....",
        ".....",
        ".....",
        "#####",
    ),
    "O": (
        ".###.",
        "#...#",
        "#...#",
        "#...#",
        "#...#",
        "#...#",
        ".###.",
    ),
    "S": (
        ".####",
        "#....",
        "#....",
        ".###.",
        "....#",
        "....#",
        "####.",
    ),
}


def _draw_glyph(pixels, glyph, left, top, scale):
    for row, line in enumerate(GLYPHS[glyph]):
        for col, cell in enumerate(line):
            if cell != "#":
                continue
            for y in range(top + row * scale, top + (row + 1) * scale):
                for x in range(left + col * scale, left + (col + 1) * scale):
                    pixels[y][x] = INK


def render_boot_splash(width=WIDTH, height=HEIGHT):
    pixels = [[BACKGROUND for _ in range(width)] for _ in range(height)]
    text = "02_OS"
    scale = 8
    glyph_width = 5 * scale
    gap = 2 * scale
    text_width = len(text) * glyph_width + (len(text) - 1) * gap
    left = (width - text_width) // 2
    top = (height - 7 * scale) // 2
    for index, glyph in enumerate(text):
        _draw_glyph(pixels, glyph, left + index * (glyph_width + gap), top, scale)
    rule_top = top + 7 * scale + scale
    rule_left = left
    rule_right = left + text_width
    for y in range(rule_top, rule_top + max(2, scale // 4)):
        for x in range(rule_left, rule_right):
            pixels[y][x] = INK
    return _bmp(pixels)


def _bmp(pixels):
    height = len(pixels)
    width = len(pixels[0])
    row_stride = (width * 3 + 3) & ~3
    pixel_size = row_stride * height
    header_size = 14 + 40
    data = bytearray(header_size + pixel_size)
    data[0:2] = b"BM"
    data[2:6] = (len(data)).to_bytes(4, "little")
    data[10:14] = header_size.to_bytes(4, "little")
    data[14:18] = (40).to_bytes(4, "little")
    data[18:22] = width.to_bytes(4, "little", signed=True)
    data[22:26] = height.to_bytes(4, "little", signed=True)
    data[26:28] = (1).to_bytes(2, "little")
    data[28:30] = (24).to_bytes(2, "little")
    data[34:38] = pixel_size.to_bytes(4, "little")
    offset = header_size
    for row in reversed(pixels):
        cursor = offset
        for red, green, blue in row:
            data[cursor] = blue
            data[cursor + 1] = green
            data[cursor + 2] = red
            cursor += 3
        offset += row_stride
    return bytes(data)


def write_boot_splash(path):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(render_boot_splash())


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "profile/airootfs/usr/share/02os/boot-splash.bmp"
    write_boot_splash(target)

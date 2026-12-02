#!/usr/bin/env python3
"""Render the 02_OS unified-kernel boot splash BMP from the canonical 02 mark.

Uses only the Python standard library so CI, ISO builds, and tests stay
byte-for-byte deterministic without Pillow or pycairo installed.
"""
from __future__ import annotations

import argparse
import json
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_SPEC = ROOT / "portal-spec.json"
DEFAULT_LOGO = ROOT / "airootfs/usr/share/plymouth/themes/02-zero-portal/logo.png"
DEFAULT_OUTPUT = ROOT / "airootfs/usr/share/02os/boot-splash.bmp"
WIDTH = 640
HEIGHT = 360
DEFAULT_BACKDROP = (249, 249, 247)


def _parse_backdrop(color: str) -> tuple[int, int, int]:
    cleaned = color.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Unsupported backdrop hex color: {color!r}")
    return (
        int(cleaned[0:2], 16),
        int(cleaned[2:4], 16),
        int(cleaned[4:6], 16),
    )


def load_backdrop(spec_path: Path | None = DEFAULT_SPEC) -> tuple[int, int, int]:
    if spec_path is not None and spec_path.is_file():
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        if "backdrop" in spec:
            return _parse_backdrop(spec["backdrop"])
    return DEFAULT_BACKDROP


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_rgba_png(path: Path) -> tuple[int, int, list[bytes]]:
    """Decode a non-interlaced 8-bit RGBA PNG using stdlib zlib only."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG file")
    pos = 8
    idat = bytearray()
    width = height = 0
    saw_ihdr = False
    while pos + 8 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, comp, flt, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            if (bit_depth, color_type, comp, flt, interlace) != (8, 6, 0, 0, 0):
                raise ValueError(
                    f"Unsupported PNG format in {path}: "
                    f"bit_depth={bit_depth} color_type={color_type} interlace={interlace}"
                )
            saw_ihdr = True
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    if not saw_ihdr or width <= 0 or height <= 0:
        raise ValueError(f"Missing IHDR in {path}")

    raw = zlib.decompress(bytes(idat))
    bpp = 4
    stride = width * bpp
    expected = height * (stride + 1)
    if len(raw) != expected:
        raise ValueError(f"Unexpected PNG data length in {path}: {len(raw)} != {expected}")

    rows: list[bytes] = []
    prev = bytes(stride)
    idx = 0
    for _ in range(height):
        ftype = raw[idx]
        idx += 1
        row = bytearray(raw[idx : idx + stride])
        idx += stride
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, up, up_left)) & 0xFF
        else:
            raise ValueError(f"Unsupported PNG filter type {ftype} in {path}")
        line = bytes(row)
        rows.append(line)
        prev = line
    return width, height, rows


def _encode_bmp_rows(width: int, height: int, rows_bgr: list[bytes]) -> bytes:
    row_stride = (width * 3 + 3) & ~3
    pad = bytes(row_stride - width * 3)
    pixel_size = row_stride * height
    header_size = 54
    header = bytearray(header_size)
    header[0:2] = b"BM"
    header[2:6] = (header_size + pixel_size).to_bytes(4, "little")
    header[10:14] = header_size.to_bytes(4, "little")
    header[14:18] = (40).to_bytes(4, "little")
    header[18:22] = width.to_bytes(4, "little", signed=True)
    header[22:26] = height.to_bytes(4, "little", signed=True)
    header[26:28] = (1).to_bytes(2, "little")
    header[28:30] = (24).to_bytes(2, "little")
    header[34:38] = pixel_size.to_bytes(4, "little")
    chunks = [bytes(header)]
    for row in reversed(rows_bgr):
        chunks.append(row)
        if pad:
            chunks.append(pad)
    return b"".join(chunks)


def render_boot_splash(
    logo_path: Path = DEFAULT_LOGO,
    width: int = WIDTH,
    height: int = HEIGHT,
    backdrop: tuple[int, int, int] | None = None,
    spec_path: Path | None = DEFAULT_SPEC,
) -> bytes:
    """Composite the canonical cyan 02 mark onto the portal backdrop as a 24-bit BMP."""
    bg_r, bg_g, bg_b = backdrop if backdrop is not None else load_backdrop(spec_path)
    src_w, src_h, src_rows = decode_rgba_png(logo_path)

    # Fit the 1024x896 Plymouth canvas so the 02 glyph spans ~70% of splash height
    # while keeping its exact canvas center aligned with Plymouth's screen center.
    # For the default 640x360 splash and 1024x896 logo, scale == 0.5 (exact 2x2 box).
    target_canvas_h = height * (448.0 / 360.0)
    scale = target_canvas_h / float(src_h)
    inv_scale = 1.0 / scale

    cx_dst = width / 2.0
    cy_dst = height / 2.0
    cx_src = src_w / 2.0
    cy_src = src_h / 2.0

    # Fast exact 2x2 box-filter path for canonical 1024x896 -> 640x360 (scale == 0.5).
    exact_half = (
        src_w % 2 == 0
        and src_h % 2 == 0
        and abs(inv_scale - 2.0) < 1e-9
    )

    bg_pixel = bytes((bg_b, bg_g, bg_r))
    rows_bgr: list[bytes] = []

    if exact_half:
        half_w = src_w // 2
        half_h = src_h // 2
        off_x = (width - half_w) // 2
        off_y = (height - half_h) // 2
        for y in range(height):
            sy_half = y - off_y
            if sy_half < 0 or sy_half >= half_h:
                rows_bgr.append(bg_pixel * width)
                continue
            r0 = src_rows[sy_half * 2]
            r1 = src_rows[sy_half * 2 + 1]
            row_out = bytearray(bg_pixel * width)
            x_start = max(0, off_x)
            x_end = min(width, off_x + half_w)
            for x in range(x_start, x_end):
                sx = (x - off_x) * 2
                i0 = sx * 4
                i1 = i0 + 4
                # Premultiplied-alpha 2x2 box average for crisp anti-aliased edges.
                a00 = r0[i0 + 3]
                a01 = r0[i1 + 3]
                a10 = r1[i0 + 3]
                a11 = r1[i1 + 3]
                a_sum = a00 + a01 + a10 + a11
                if a_sum == 0:
                    continue
                r_pre = r0[i0] * a00 + r0[i1] * a01 + r1[i0] * a10 + r1[i1] * a11
                g_pre = r0[i0 + 1] * a00 + r0[i1 + 1] * a01 + r1[i0 + 1] * a10 + r1[i1 + 1] * a11
                b_pre = r0[i0 + 2] * a00 + r0[i1 + 2] * a01 + r1[i0 + 2] * a10 + r1[i1 + 2] * a11
                inv_a = 1020 - a_sum  # 4 * 255 - a_sum
                # Final = (premultiplied + bg * (1 - alpha)) / 1020
                out_r = (r_pre + bg_r * inv_a + 510) // 1020
                out_g = (g_pre + bg_g * inv_a + 510) // 1020
                out_b = (b_pre + bg_b * inv_a + 510) // 1020
                o = x * 3
                row_out[o] = out_b
                row_out[o + 1] = out_g
                row_out[o + 2] = out_r
            rows_bgr.append(bytes(row_out))
    else:
        for y in range(height):
            sy_f = (y + 0.5 - cy_dst) * inv_scale + cy_src - 0.5
            sy0 = int(sy_f) if sy_f >= 0 else int(sy_f) - 1
            sy1 = sy0 + 1
            wy = sy_f - sy0
            if sy1 < 0 or sy0 >= src_h:
                rows_bgr.append(bg_pixel * width)
                continue
            r0 = src_rows[max(0, min(src_h - 1, sy0))]
            r1 = src_rows[max(0, min(src_h - 1, sy1))]
            row_out = bytearray(bg_pixel * width)
            for x in range(width):
                sx_f = (x + 0.5 - cx_dst) * inv_scale + cx_src - 0.5
                sx0 = int(sx_f) if sx_f >= 0 else int(sx_f) - 1
                sx1 = sx0 + 1
                if sx1 < 0 or sx0 >= src_w:
                    continue
                wx = sx_f - sx0
                c0 = max(0, min(src_w - 1, sx0)) * 4
                c1 = max(0, min(src_w - 1, sx1)) * 4
                w00 = (1.0 - wx) * (1.0 - wy)
                w01 = wx * (1.0 - wy)
                w10 = (1.0 - wx) * wy
                w11 = wx * wy
                a00 = r0[c0 + 3] / 255.0
                a01 = r0[c1 + 3] / 255.0
                a10 = r1[c0 + 3] / 255.0
                a11 = r1[c1 + 3] / 255.0
                alpha = w00 * a00 + w01 * a01 + w10 * a10 + w11 * a11
                if alpha <= 0.0:
                    continue
                r_pre = w00 * r0[c0] * a00 + w01 * r0[c1] * a01 + w10 * r1[c0] * a10 + w11 * r1[c1] * a11
                g_pre = w00 * r0[c0 + 1] * a00 + w01 * r0[c1 + 1] * a01 + w10 * r1[c0 + 1] * a10 + w11 * r1[c1 + 1] * a11
                b_pre = w00 * r0[c0 + 2] * a00 + w01 * r0[c1 + 2] * a01 + w10 * r1[c0 + 2] * a10 + w11 * r1[c1 + 2] * a11
                inv_a = 1.0 - alpha
                o = x * 3
                row_out[o] = max(0, min(255, round(b_pre + bg_b * inv_a)))
                row_out[o + 1] = max(0, min(255, round(g_pre + bg_g * inv_a)))
                row_out[o + 2] = max(0, min(255, round(r_pre + bg_r * inv_a)))
            rows_bgr.append(bytes(row_out))

    return _encode_bmp_rows(width, height, rows_bgr)


def write_boot_splash(
    output_path: Path = DEFAULT_OUTPUT,
    logo_path: Path = DEFAULT_LOGO,
    spec_path: Path = DEFAULT_SPEC,
    width: int = WIDTH,
    height: int = HEIGHT,
) -> bytes:
    bmp = render_boot_splash(
        logo_path=logo_path,
        width=width,
        height=height,
        spec_path=spec_path,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(bmp)
    return bmp


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logo", type=Path, default=DEFAULT_LOGO)
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    parser.add_argument("--check", action="store_true", help="Verify committed BMP matches generated bytes")
    args = parser.parse_args()

    rendered = render_boot_splash(
        logo_path=args.logo,
        width=args.width,
        height=args.height,
        spec_path=args.spec,
    )
    if args.check:
        if not args.output.is_file():
            raise SystemExit(f"Missing boot splash: {args.output}")
        if args.output.read_bytes() != rendered:
            raise SystemExit(f"Boot splash out of sync with logo/spec: {args.output}")
        print(f"OK {args.output} ({len(rendered):,} bytes)")
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(rendered)
    print(f"wrote {args.output} {args.width}x{args.height} ({len(rendered):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

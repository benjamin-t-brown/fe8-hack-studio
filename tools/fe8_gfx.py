"""Pure-stdlib PNG codec, 16-color GBA quantizer, and FE8 portrait/sprite packer.

Shared by server/assets.py (Studio previews & uploads) and tools/build_rom.py
(packing custom portraits and standing map sprites into MyHack.gba).
"""
import struct
import zlib

# (x, y, width, height, first tile) pieces of the 80x72 face in a 32-tile-wide sheet
# (gSprite_Face80x72 in src/face.c). Matches server/rom_assets.py.
FACE_PIECES = (
    (8, 0, 64, 32, 0x00), (8, 32, 64, 32, 0x08),
    (8, 64, 32, 8, 0x10), (40, 64, 32, 8, 0x50),
    (0, 48, 8, 16, 0x15), (72, 48, 8, 16, 0x16),
    (0, 64, 8, 8, 0x55), (72, 64, 8, 8, 0x56),
)
FRAME_SIZES = ((16, 16), (16, 32), (32, 32), (48, 48), (64, 64))
# Size codes 3 and 4 are Studio's giant sprites: FE8 itself only knows 0..2.
GIANT_SIZES = (3, 4)
# FE8 (US) ROM offsets of the 16-color map sprite (unit) palettes.
MAP_PALETTE_OFFSETS = {"player": 0x59EE20, "enemy": 0x59EE40, "npc": 0x59EE60,
                       "grey": 0x59EE80, "link": 0x59EEA0}
# FE8 (US) 16x16 item icon sheet (item_icon_tiles) and the palette items are drawn with.
ITEM_ICON_TILES, ITEM_ICON_PALETTE = 0x5926F4, 0x5996F4
VANILLA_ITEM_ICONS = 224
# ItemData.iconId is a byte, and FE8's VRAM slot table stores iconId+1 in a byte with 0
# meaning free, so 255 would leave its slot looking empty.
ITEM_ICON_MAX_ID = 254
ITEM_ICON_SIZE = 128  # four 4bpp tiles


class GfxError(ValueError):
    """Invalid PNG or unsupported image format."""


# ---------- PNG encode / decode (stdlib only) ----------

def encode_png(width, height, rgba):
    """Encode raw RGBA bytes as an 8-bit RGBA PNG."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    stride = width * 4
    rows = b"".join(b"\0" + bytes(rgba[y * stride:(y + 1) * stride]) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def encode_indexed_png(width, height, indices, palette_bgr555):
    """Encode 0..15 palette indices as an 8-bit indexed PNG (PLTE + tRNS, index 0 transparent)."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    palette = (list(palette_bgr555) + [0] * 16)[:16]
    rows = b"".join(b"\0" + bytes(indices[y * width:(y + 1) * width]) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 3, 0, 0, 0))
            + chunk(b"PLTE", b"".join(bytes(bgr555_to_rgb(c)) for c in palette))
            + chunk(b"tRNS", b"\0")
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def is_indexed_png(data):
    return len(data) > 25 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[25] == 3


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode_png(data, max_height=2048):
    """Decode an 8-bit non-interlaced PNG to (width, height, rgba bytearray)."""
    return _decode(data, max_height)[:3]


def _decode(data, max_height):
    """decode_png plus, for indexed PNGs, (indices, palette, alphas); otherwise None."""
    if not data or len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise GfxError("not a PNG file")
    pos = 8
    width = height = bit_depth = color_type = interlace = None
    palette, trns, idat = [], None, bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length:
            raise GfxError("truncated PNG chunk")
        pos += 12 + length
        if kind == b"IHDR":
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", body)
            if comp != 0 or filt != 0:
                raise GfxError("unsupported PNG compression/filter")
        elif kind == b"PLTE":
            palette = [(body[i], body[i + 1], body[i + 2]) for i in range(0, len(body) - 2, 3)]
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat.extend(body)
        elif kind == b"IEND":
            break
    if width is None or not (1 <= width <= 2048 and 1 <= height <= max_height):
        raise GfxError("invalid PNG dimensions")
    if interlace != 0:
        raise GfxError("interlaced PNGs are not supported (re-save as non-interlaced)")
    if bit_depth not in (4, 8) or color_type not in (0, 2, 3, 4, 6):
        raise GfxError(f"unsupported PNG format (depth={bit_depth}, type={color_type})")
    if bit_depth == 4 and color_type != 3:
        raise GfxError("4-bit PNGs are only supported for indexed color")

    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as error:
        raise GfxError(f"corrupt PNG image data: {error}")

    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    bpp = 1 if bit_depth == 4 else channels
    row_bytes = (width + 1) // 2 if bit_depth == 4 else width * channels
    expected = (row_bytes + 1) * height
    if len(raw) < expected:
        raise GfxError("truncated PNG scanlines")

    prev = bytearray(row_bytes)
    rgba = bytearray(width * height * 4)
    pixels = bytearray(width * height) if color_type == 3 else None
    src = 0
    for y in range(height):
        filt = raw[src]
        src += 1
        row = bytearray(raw[src:src + row_bytes])
        src += row_bytes
        if filt == 1:
            for i in range(bpp, row_bytes):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
        elif filt == 2:
            for i in range(row_bytes):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif filt == 3:
            for i in range(row_bytes):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filt == 4:
            for i in range(row_bytes):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                upleft = prev[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + _paeth(left, up, upleft)) & 0xFF
        elif filt != 0:
            raise GfxError(f"unknown PNG filter {filt}")
        prev = row

        out = y * width * 4
        if color_type == 6:
            rgba[out:out + width * 4] = row
        elif color_type == 2:
            tkey = struct.unpack(">HHH", trns) if trns and len(trns) >= 6 else None
            for x in range(width):
                r, g, b = row[x * 3], row[x * 3 + 1], row[x * 3 + 2]
                a = 0 if tkey == (r, g, b) else 255
                rgba[out + x * 4:out + x * 4 + 4] = bytes((r, g, b, a))
        elif color_type == 3:
            for x in range(width):
                idx = (row[x >> 1] >> (4 if (x & 1) == 0 else 0)) & 0xF if bit_depth == 4 else row[x]
                pixels[y * width + x] = idx
                r, g, b = palette[idx] if idx < len(palette) else (0, 0, 0)
                a = trns[idx] if trns and idx < len(trns) else 255
                rgba[out + x * 4:out + x * 4 + 4] = bytes((r, g, b, a))
        elif color_type == 4:
            for x in range(width):
                v, a = row[x * 2], row[x * 2 + 1]
                rgba[out + x * 4:out + x * 4 + 4] = bytes((v, v, v, a))
        elif color_type == 0:
            tkey = struct.unpack(">H", trns)[0] if trns and len(trns) >= 2 else None
            for x in range(width):
                v = row[x]
                a = 0 if tkey == v else 255
                rgba[out + x * 4:out + x * 4 + 4] = bytes((v, v, v, a))
    indexed = None
    if color_type == 3:
        alphas = [trns[i] if trns and i < len(trns) else 255 for i in range(256)]
        indexed = (pixels, palette, alphas)
    return width, height, rgba, indexed


def read_gba_indices(data):
    """(width, height, indices, palette_bgr555[16], used) of a PNG already in GBA form.

    That means indexed, at most 16 colors used and index 0 (if used) transparent.
    Returns None otherwise, and the caller quantizes the RGBA pixels instead.
    """
    width, height, _, indexed = _decode(data, 2048)
    if indexed is None:
        return None
    pixels, palette, alphas = indexed
    remap = {}
    for i in set(pixels):
        if alphas[i] < 128:
            remap[i] = 0
        elif 0 < i < 16 and i < len(palette):
            remap[i] = i
        else:
            return None
    indices = bytearray(remap[i] for i in pixels)
    colors = [rgb_to_bgr555(*c) for c in palette[:16]]
    return width, height, indices, colors + [0] * (16 - len(colors)), set(indices) - {0}


# ---------- Resize / Crop / GBA 16-Color Quantizer ----------

def crop_rgba(rgba, src_w, x0, y0, dst_w, dst_h):
    out = bytearray(dst_w * dst_h * 4)
    for y in range(dst_h):
        s = ((y0 + y) * src_w + x0) * 4
        d = y * dst_w * 4
        out[d:d + dst_w * 4] = rgba[s:s + dst_w * 4]
    return out


def resize_nearest(rgba, src_w, src_h, dst_w, dst_h):
    if src_w == dst_w and src_h == dst_h:
        return bytearray(rgba)
    out = bytearray(dst_w * dst_h * 4)
    for y in range(dst_h):
        sy = (y * src_h) // dst_h
        for x in range(dst_w):
            sx = (x * src_w) // dst_w
            s = (sy * src_w + sx) * 4
            d = (y * dst_w + x) * 4
            out[d:d + 4] = rgba[s:s + 4]
    return out


def _crop_indices(indices, src_w, x0, y0, dst_w, dst_h):
    return bytearray().join(
        indices[(y0 + y) * src_w + x0:(y0 + y) * src_w + x0 + dst_w] for y in range(dst_h))


def _resize_indices(indices, src_w, src_h, dst_w, dst_h):
    return bytearray(indices[(y * src_h // dst_h) * src_w + x * src_w // dst_w]
                     for y in range(dst_h) for x in range(dst_w))


def rgb_to_bgr555(r, g, b):
    return (r >> 3) | ((g >> 3) << 5) | ((b >> 3) << 10)


def bgr555_to_rgb(c):
    return ((c & 0x1F) * 255 // 31, ((c >> 5) & 0x1F) * 255 // 31, ((c >> 10) & 0x1F) * 255 // 31)


def _median_cut(color_counts, max_colors=15):
    """Quantize {bgr555: count} to at most max_colors BGR555 values."""
    if len(color_counts) <= max_colors:
        return [c for c, _ in sorted(color_counts.items(), key=lambda kv: -kv[1])]

    buckets = [[(c & 0x1F, (c >> 5) & 0x1F, (c >> 10) & 0x1F, cnt) for c, cnt in color_counts.items()]]
    while len(buckets) < max_colors:
        best_i, best_span = -1, -1
        for i, b in enumerate(buckets):
            if len(b) < 2:
                continue
            span = max(max(p[ch] for p in b) - min(p[ch] for p in b) for ch in range(3))
            if span > best_span:
                best_span, best_i = span, i
        if best_i < 0 or best_span == 0:
            break
        bucket = buckets.pop(best_i)
        ranges = [max(p[ch] for p in bucket) - min(p[ch] for p in bucket) for ch in range(3)]
        axis = ranges.index(max(ranges))
        bucket.sort(key=lambda p: p[axis])
        total = sum(p[3] for p in bucket)
        acc, split = 0, len(bucket) // 2
        for idx, p in enumerate(bucket):
            acc += p[3]
            if acc >= total // 2 and 0 < idx < len(bucket):
                split = idx
                break
        buckets.append(bucket[:split])
        buckets.append(bucket[split:])

    result = []
    for b in buckets:
        w = sum(p[3] for p in b) or 1
        r = round(sum(p[0] * p[3] for p in b) / w)
        g = round(sum(p[1] * p[3] for p in b) / w)
        bl = round(sum(p[2] * p[3] for p in b) / w)
        c = min(31, r) | (min(31, g) << 5) | (min(31, bl) << 10)
        if c not in result:
            result.append(c)
    return result


def quantize_16(rgba, width, height, fixed_palette_bgr555=None):
    """Map RGBA pixels to 4-bit palette indices (0 = transparent, 1..15 = opaque).

    Returns (indices bytearray, palette_bgr555 list[16], palette_rgba list[16]).
    """
    n = width * height
    has_alpha = any(rgba[i * 4 + 3] < 128 for i in range(n))
    bg_key = None if has_alpha else (rgba[0], rgba[1], rgba[2])

    counts = {}
    opaque_flags = bytearray(n)
    for i in range(n):
        r, g, b, a = rgba[i * 4:i * 4 + 4]
        if a < 128 or (bg_key is not None and (r, g, b) == bg_key):
            continue
        opaque_flags[i] = 1
        c = rgb_to_bgr555(r, g, b)
        counts[c] = counts.get(c, 0) + 1

    if fixed_palette_bgr555 is not None:
        pal = list(fixed_palette_bgr555[:16])
        while len(pal) < 16:
            pal.append(0)
    else:
        colors = _median_cut(counts, 15)
        pal = [0] + colors
        while len(pal) < 16:
            pal.append(0)

    pal_rgb = [bgr555_to_rgb(c) for c in pal]
    pal_rgba = [(0, 0, 0, 0)] + [(r, g, b, 255) for r, g, b in pal_rgb[1:]]
    cache = {}
    indices = bytearray(n)
    for i in range(n):
        if not opaque_flags[i]:
            continue
        r, g, b = rgba[i * 4], rgba[i * 4 + 1], rgba[i * 4 + 2]
        c = rgb_to_bgr555(r, g, b)
        idx = cache.get(c)
        if idx is None:
            tr, tg, tb = bgr555_to_rgb(c)
            best_idx, best_d = 1, 1 << 30
            for j in range(1, len(pal)):
                if fixed_palette_bgr555 is None and j > len(counts) and pal[j] == 0 and j > 1:
                    continue
                pr, pg, pb = pal_rgb[j]
                d = (tr - pr) ** 2 + (tg - pg) ** 2 + (tb - pb) ** 2
                if d < best_d:
                    best_d, best_idx = d, j
            cache[c] = idx = best_idx
        indices[i] = idx
    return indices, pal, pal_rgba


def indices_to_rgba(indices, width, height, pal_rgba):
    out = bytearray(width * height * 4)
    for i, idx in enumerate(indices):
        out[i * 4:i * 4 + 4] = bytes(pal_rgba[idx & 0xF])
    return out


# ---------- 4bpp GBA Tile Packing ----------

def _write_tile_4bpp(buf, tile_index, indices, img_w, x0, y0):
    dst = tile_index * 32
    for row in range(8):
        src = (y0 + row) * img_w + x0
        for col in range(4):
            lo = indices[src + col * 2] & 0xF
            hi = indices[src + col * 2 + 1] & 0xF
            buf[dst] = lo | (hi << 4)
            dst += 1


def _portrait_indices(png_bytes, mini_png_bytes):
    """Keep the artist's palette order when mug and mini are indexed with one shared palette."""
    mug = read_gba_indices(png_bytes)
    if mug is None or (mug[0], mug[1]) == (128, 112):
        return None
    w, h, indices, palette, used = mug
    mug_idx = _resize_indices(indices, w, h, 80, 72)
    if not mini_png_bytes:
        head = _crop_indices(mug_idx, 80, 8, 0, 64, 64)
        return mug_idx, _resize_indices(head, 64, 64, 32, 32), palette
    mini = read_gba_indices(mini_png_bytes)
    if mini is None:
        return None
    mw, mh, mindices, mpalette, mused = mini
    if any(palette[i] != mpalette[i] for i in used & mused):
        return None
    shared = [mpalette[i] if i in mused else palette[i] for i in range(16)]
    return mug_idx, _resize_indices(mindices, mw, mh, 32, 32), shared


def pack_portrait(png_bytes, mini_png_bytes=None):
    """Convert a PNG (plain portrait or 128x112 FE8 hackbox) into FE8 portrait data.

    Returns dict with:
      mug_4bpp (4096 bytes), mini_4bpp (512 bytes), mouth_4bpp (1536 bytes),
      palette_bgr555 (list[16]), palette_bytes (32 bytes),
      mug_png (80x72 PNG), mini_png (32x32 PNG).
    """
    native = _portrait_indices(png_bytes, mini_png_bytes)
    if native:
        mug_idx, mini_idx, pal = native
    else:
        w, h, rgba = decode_png(png_bytes)
        if w == 128 and h == 112:
            mug_rgba = crop_rgba(rgba, w, 0, 0, 80, 72)
            mini_rgba = crop_rgba(rgba, w, 96, 16, 32, 32)
        else:
            mug_rgba = resize_nearest(rgba, w, h, 80, 72)
            if mini_png_bytes:
                mw, mh, mrgba = decode_png(mini_png_bytes)
                mini_rgba = resize_nearest(mrgba, mw, mh, 32, 32)
            else:
                head = crop_rgba(mug_rgba, 80, 8, 0, 64, 64)
                mini_rgba = resize_nearest(head, 64, 64, 32, 32)

        # Quantize mug + mini together so they share one 16-color FE8 palette.
        combined = bytearray(mug_rgba) + bytearray(mini_rgba)
        # Use a 1-D height of (80*72 + 32*32) pixels via a virtual width of 16.
        total_px = 80 * 72 + 32 * 32
        all_idx, pal, pal_rgba = quantize_16(combined, 16, total_px // 16)
        mug_idx = all_idx[:80 * 72]
        mini_idx = all_idx[80 * 72:]

    # Pack 80x72 mug into FE8's 32x4-tile (128-tile = 4096-byte) face sheet.
    mug_4bpp = bytearray(128 * 32)
    for x, y, pw, ph, first in FACE_PIECES:
        for row in range(ph // 8):
            for col in range(pw // 8):
                _write_tile_4bpp(mug_4bpp, first + row * 32 + col, mug_idx, 80, x + col * 8, y + row * 8)

    # Pack 32x32 mini-mug into 16 tiles (512 bytes).
    mini_4bpp = bytearray(16 * 32)
    for index in range(16):
        _write_tile_4bpp(mini_4bpp, index, mini_idx, 32, (index % 4) * 8, (index // 4) * 8)

    # Pack 6 static mouth frames (32x16 each = 8 tiles * 6 = 48 tiles = 1536 bytes)
    # copied from the mug's mouth area (x=24..56, y=40..56) so talking never glitches.
    mouth_4bpp = bytearray(48 * 32)
    for frame in range(6):
        for row in range(2):
            for col in range(4):
                _write_tile_4bpp(mouth_4bpp, frame * 8 + row * 4 + col, mug_idx, 80, 24 + col * 8, 40 + row * 8)

    pal_bytes = struct.pack("<16H", *pal)
    mug_png = encode_indexed_png(80, 72, mug_idx, pal)
    mini_png = encode_indexed_png(32, 32, mini_idx, pal)
    return {
        "mug_4bpp": bytes(mug_4bpp),
        "mini_4bpp": bytes(mini_4bpp),
        "mouth_4bpp": bytes(mouth_4bpp),
        "palette_bgr555": pal,
        "palette_bytes": pal_bytes,
        "mug_png": mug_png,
        "mini_png": mini_png,
    }


def _match_faction_indices(png_bytes, palettes):
    """Indices of an indexed PNG drawn with any of the given fixed palettes, else None."""
    native = read_gba_indices(png_bytes)
    if native is None:
        return None
    _, _, indices, palette, used = native
    if any(all(palette[i] == other[i] for i in used) for other in palettes):
        return indices
    return None


def pack_map_sprite(png_bytes, size_code=None, palette_bgr555=None, alt_palettes=()):
    """Convert a PNG into an FE8 3-frame standing map sprite sheet.

    Accepts 16x16, 16x32, 32x32 (single frame, duplicated to 3 frames) or
    16x48, 16x96, 32x96 (3 stacked standing frames). Other sizes are resized
    to the requested size_code (default 0 = 16x16, or 1 = 16x32 if taller).

    Giant sprites are size 3 (48x48 or 48x144) and 4 (64x64 or 64x192). They
    also get "giant_frames" (for the OAM hook) and a 32x32 "fallback_4bpp".
    """
    w, h, rgba = decode_png(png_bytes)
    native = None
    if palette_bgr555 is not None:
        native = _match_faction_indices(png_bytes, (palette_bgr555, *alt_palettes))
    if native is not None:
        # Resize the indices themselves, carried in the red channel.
        rgba = bytearray(b for i in native for b in (i, 0, 0, 255))
    if size_code is None:
        if (w, h) in ((16, 16), (16, 48)):
            size_code = 0
        elif (w, h) in ((16, 32), (16, 96)):
            size_code = 1
        elif (w, h) in ((32, 32), (32, 96)):
            size_code = 2
        elif w == 48 and h in (48, 144):
            size_code = 3
        elif w == 64 and h in (64, 192):
            size_code = 4
        elif w > 24:
            size_code = 2
        elif h > 24:
            size_code = 1
        else:
            size_code = 0
    if size_code not in range(len(FRAME_SIZES)):
        raise GfxError("sprite size must be 0 (16x16), 1 (16x32), 2 (32x32), 3 (48x48) or 4 (64x64)")
    fw, fh = FRAME_SIZES[size_code]
    if w == fw and h == fh * 3:
        sheet_rgba = rgba
    elif w == fw and h == fh:
        sheet_rgba = bytearray(rgba) * 3
    else:
        frame = resize_nearest(rgba, w, h, fw, fh)
        sheet_rgba = bytearray(frame) * 3

    if native is not None:
        indices, pal = bytearray(sheet_rgba[0::4]), list(palette_bgr555[:16])
    else:
        indices, pal, _ = quantize_16(sheet_rgba, fw, fh * 3, fixed_palette_bgr555=palette_bgr555)
    sheet_4bpp = _tiles_4bpp(indices, fw, fh * 3)

    frame0_idx = indices[:fw * fh]
    preview_png = encode_indexed_png(fw, fh, frame0_idx, pal)
    sheet_png = encode_indexed_png(fw, fh * 3, indices, pal)
    packed = {
        "size_code": size_code,
        "width": fw,
        "height": fh,
        "sheet_4bpp": bytes(sheet_4bpp),
        "frame0_indices": bytes(frame0_idx),
        "sheet_indices": bytes(indices),
        "preview_png": preview_png,
        "sheet_png": sheet_png,
    }
    if size_code in GIANT_SIZES:
        frames = [bytes(indices[f * fw * fh:(f + 1) * fw * fh]) for f in range(3)]
        packed["giant_frames"] = [_giant_frame_4bpp(frame, fw, fh) for frame in frames]
        packed["fallback_4bpp"] = _tiles_4bpp(
            b"".join(bytes(_resize_indices(frame, fw, fh, 32, 32)) for frame in frames), 32, 96)
    return packed


def _tiles_4bpp(indices, width, height):
    tiles_x = width // 8
    out = bytearray(tiles_x * (height // 8) * 32)
    for ty in range(height // 8):
        for tx in range(tiles_x):
            _write_tile_4bpp(out, ty * tiles_x + tx, indices, width, tx * 8, ty * 8)
    return bytes(out)


def _giant_frame_4bpp(indices, width, height):
    """One frame centred and bottom aligned in 64x64, as four 32x32 OBJs (TL, TR, BL, BR)."""
    canvas = bytearray(64 * 64)
    left, top = (64 - width) // 2, 64 - height
    for y in range(height):
        at = (top + y) * 64 + left
        canvas[at:at + width] = indices[y * width:(y + 1) * width]
    return b"".join(_tiles_4bpp(_crop_indices(canvas, 64, x, y, 32, 32), 32, 32)
                    for y in (0, 32) for x in (0, 32))


def giant_template_png(size_code, palette_bgr555):
    """A 3-frame placeholder sheet to start a new giant sprite from."""
    width, height = FRAME_SIZES[size_code]
    luma = [sum(bgr555_to_rgb(c)) for c in palette_bgr555[:16]]
    dark = min(range(1, 16), key=luma.__getitem__)
    body = 9  # the faction color ramp starts around here
    indices = bytearray(width * height * 3)
    for frame in range(3):
        bob = (0, 1, 2)[frame]
        rx, ry = width * 0.34, height * 0.40 - bob / 2
        cx, cy = (width - 1) / 2, height - 3 - ry
        for y in range(height):
            for x in range(width):
                d = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
                if d <= 1:
                    edge = ((abs(x - cx) + 1.2) / rx) ** 2 + ((abs(y - cy) + 1.2) / ry) ** 2 > 1
                    indices[(frame * height + y) * width + x] = dark if edge else body
    return encode_indexed_png(width, height * 3, indices, palette_bgr555)


def pack_moving_map_sprite(png_bytes, palette_bgr555, alt_palettes=()):
    """Pack a 15-frame moving map sprite PNG (480x32 horizontal or 32x480 vertical) into 4bpp.

    Each frame is 32x32 (4x4 = 16 tiles), 15 frames = 240 tiles = 7680 bytes raw.
    """
    w, h, rgba = decode_png(png_bytes)
    if w == 480 and h == 32:
        horiz = True
    elif w == 32 and h == 480:
        horiz = False
    else:
        raise GfxError(f"moving map sprite must be 480x32 (horizontal) or 32x480 (vertical), got {w}x{h}")
    indices = _match_faction_indices(png_bytes, (palette_bgr555, *alt_palettes))
    if indices is None:
        indices = quantize_16(rgba, w, h, fixed_palette_bgr555=palette_bgr555)[0]
    sheet_4bpp = bytearray(15 * 16 * 32)
    for f in range(15):
        fx = f * 32 if horiz else 0
        fy = 0 if horiz else f * 32
        for ty in range(4):
            for tx in range(4):
                _write_tile_4bpp(sheet_4bpp, f * 16 + ty * 4 + tx, indices, w, fx + tx * 8, fy + ty * 8)
    # Normalize to a 480x32 horizontal strip for export and Studio preview.
    strip = indices
    if not horiz:
        strip = bytearray(480 * 32)
        for f in range(15):
            for y in range(32):
                src = (f * 32 + y) * 32
                dst = y * 480 + f * 32
                strip[dst:dst + 32] = indices[src:src + 32]
    return {"sheet_4bpp": bytes(sheet_4bpp), "strip_indices": bytes(strip),
            "strip_png": encode_indexed_png(480, 32, strip, palette_bgr555)}


def crop_sprite_frame_png(png_bytes, frame=0):
    """Extract frame `frame` (0..2) from a 3-frame vertical standing sprite strip, or return as-is."""
    w, h, rgba = decode_png(png_bytes)
    if (w, h) in ((16, 48), (16, 96), (32, 96), (48, 144), (64, 192)):
        fh = h // 3
        f = max(0, min(2, frame))
        return encode_png(w, fh, crop_rgba(rgba, w, 0, f * fh, w, fh))
    return png_bytes


def render_indices_png(indices, width, height, palette_bgr555):
    """RGBA preview of palette indices in a FE8 faction palette."""
    pal_rgba = [(0, 0, 0, 0)] + [(*bgr555_to_rgb(c), 255) for c in palette_bgr555[1:16]]
    return encode_png(width, height, indices_to_rgba(indices, width, height, pal_rgba))


# ---------- 16x16 Item Icons ----------

def pack_item_icon(png_bytes, palette_bgr555):
    """Convert a PNG into one FE8 item icon drawn with the shared item icon palette.

    An indexed PNG that already uses that palette keeps its indices; anything else
    is quantized to it. Other sizes are resized to 16x16. Returns dict with
    tiles_4bpp (128 bytes), indices (256 bytes) and png (indexed 16x16 PNG).
    """
    palette = [c & 0x7FFF for c in palette_bgr555[:16]]
    indices = None
    native = read_gba_indices(png_bytes)
    if native is not None:
        w, h, source, colors, used = native
        if all(colors[i] == palette[i] for i in used):
            indices = _resize_indices(source, w, h, 16, 16)
    if indices is None:
        w, h, rgba = decode_png(png_bytes)
        indices = quantize_16(resize_nearest(rgba, w, h, 16, 16), 16, 16, fixed_palette_bgr555=palette)[0]
    tiles = bytearray(ITEM_ICON_SIZE)
    for index in range(4):
        _write_tile_4bpp(tiles, index, indices, 16, index % 2 * 8, index // 2 * 8)
    return {"tiles_4bpp": bytes(tiles), "indices": bytes(indices),
            "png": encode_indexed_png(16, 16, indices, palette)}


def item_icon_tiles_to_png(tiles, palette_bgr555):
    """Indexed 16x16 PNG of one 128-byte item icon, keeping its palette indices."""
    indices = bytearray(256)
    for y in range(16):
        for x in range(16):
            byte = tiles[((y // 8) * 2 + x // 8) * 32 + (y % 8) * 4 + (x % 8) // 2]
            indices[y * 16 + x] = byte >> (4 * (x & 1)) & 0xF
    return encode_indexed_png(16, 16, indices, [c & 0x7FFF for c in palette_bgr555[:16]])


# ---------- Chapter Title Card Bitmap Renderer ----------

FE8_SERIF_FONT_TABLE = 0x58F6F4  # gFont_Talk / serif font pointer table in FE8 US
FE8_CHAP_TITLE_CENTER_X = 98     # Matches vanilla Prologue title banner centering (x=57..140)


def render_chapter_title_4bpp(rom_bytes, text):
    """Render a chapter title string into a 256x16 4bpp FE8 chapter title-card bitmap (2048 bytes).

    Uses FE8's own built-in serif glyph table from the base ROM and maps pixels to
    gPal_08A07AD8 indices (0=transparent, 1=bright fill, 2=dark outline/shadow, 5=mid-tone).
    """
    gba = 0x08000000
    glyphs = []
    total_w = 0
    for ch in text:
        code = ord(ch)
        if code < 0x20 or code > 0x7E:
            continue
        ptr = struct.unpack_from("<I", rom_bytes, FE8_SERIF_FONT_TABLE + code * 4)[0]
        if not (gba <= ptr < gba + len(rom_bytes) - 72):
            total_w += 4
            glyphs.append((4, None))
            continue
        goff = ptr - gba
        gw = rom_bytes[goff + 5]
        rows = struct.unpack_from("<16I", rom_bytes, goff + 8)
        glyphs.append((gw, rows))
        total_w += gw

    width, height = 256, 16
    indices = bytearray(width * height)
    # 2bpp glyph values -> gPal_08A07AD8 indices: 3->1 (bright), 2->2 (shadow), 1->5 (mid)
    lut = (0, 5, 2, 1)
    cursor_x = max(2, min(width - total_w - 2, FE8_CHAP_TITLE_CENTER_X - total_w // 2))
    for gw, rows in glyphs:
        if rows is not None:
            for y in range(16):
                row_bits = rows[y]
                if not row_bits:
                    continue
                for x in range(16):
                    px = (row_bits >> (x * 2)) & 3
                    if px:
                        dx = cursor_x + x
                        if 0 <= dx < width:
                            val = lut[px]
                            if val == 1 or indices[y * width + dx] == 0:
                                indices[y * width + dx] = val
        cursor_x += gw

    # Add a crisp 1px dark outline (index 2) around bright stroke pixels (index 1).
    outlined = bytearray(indices)
    for y in range(height):
        for x in range(width):
            if indices[y * width + x] == 1:
                for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < height and 0 <= nx < width and outlined[ny * width + nx] == 0:
                        outlined[ny * width + nx] = 2

    out = bytearray(64 * 32)
    for ty in range(2):
        for tx in range(32):
            _write_tile_4bpp(out, ty * 32 + tx, outlined, width, tx * 8, ty * 8)
    return bytes(out)

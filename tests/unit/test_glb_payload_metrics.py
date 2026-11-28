from scripts.engines.optimize_master import _dimensions, rgba8_mip_bytes


def test_texture_memory_includes_rectangular_mip_tail():
    assert rgba8_mip_bytes(8, 2) == 4 * (16 + 4 + 2 + 1)
    assert rgba8_mip_bytes(1, 1) == 4
    assert rgba8_mip_bytes(0, 1) == 0


def test_embedded_image_dimensions():
    png = b"\x89PNG\r\n\x1a\n" + bytes(8) + (128).to_bytes(4, "big") + (256).to_bytes(4, "big")
    jpeg = b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x40\x00\x20\x01\x01\x11\x00"
    assert _dimensions(png) == (128, 256)
    assert _dimensions(jpeg) == (32, 64)
    assert _dimensions(b"") is None


def test_webp_sizes_cover_lossy_lossless_and_extended_headers():
    prefix = b"RIFF" + bytes(4) + b"WEBP"
    extended = prefix + b"VP8X" + bytes(8) + b"\xff\x0f\x00\xff\x07\x00"
    lossy = prefix + b"VP8 " + bytes(7) + b"\x9d\x01\x2a" + b"\x00\x10\x00\x08"
    lossless = prefix + b"VP8L" + bytes(4) + b"/" + ((2047 << 14) | 4095).to_bytes(4, "little")
    for image in (extended, lossy, lossless):
        assert _dimensions(image) == (4096, 2048)

"""Draw the web player's app icons (spark_music/player/icon-*.png). Run once; output is committed.

    .venv/bin/python tools/make_player_icons.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "spark_music" / "player"
BG, INK = (58, 91, 217), (255, 255, 255)  # the page's accent blue


def icon(size: int, maskable: bool) -> Image.Image:
    s = 4  # draw big, then shrink, for smooth edges
    n = size * s
    im = Image.new("RGB", (n, n), BG)
    d = ImageDraw.Draw(im)
    if not maskable:  # plain icons get rounded corners; maskable ones are cropped by the OS
        im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([0, 0, n - 1, n - 1], radius=n * 0.22, fill=BG)
    # Two beamed eighth notes, kept inside the maskable safe zone (centre 80%).
    u = n / 100
    heads = [(34, 70), (66, 62)]
    for x, y in heads:
        d.ellipse([(x - 10) * u, (y - 7) * u, (x + 10) * u, (y + 7) * u], fill=INK)
    w = 4.2
    for x, y in heads:
        d.rectangle([(x + 10 - w) * u, (y - 44) * u, (x + 10) * u, y * u], fill=INK)
    d.polygon([((34 + 10 - w) * u, 26 * u), ((66 + 10) * u, 18 * u),
               ((66 + 10) * u, 28 * u), ((34 + 10 - w) * u, 36 * u)], fill=INK)
    return im.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    for size in (192, 512):
        icon(size, False).save(OUT / f"icon-{size}.png")
        icon(size, True).save(OUT / f"icon-maskable-{size}.png")
    icon(180, True).save(OUT / "apple-touch-icon.png")  # iOS rounds it itself
    print("wrote icons to", OUT)

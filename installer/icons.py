"""Generate Windows and in-app icons from the full, square artwork."""
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ASSETS = Path(__file__).resolve().parents[1] / 'assets'
SIZES = (16, 20, 24, 28, 32, 36, 40, 48, 56, 64, 72, 80, 96, 128, 256)


def write_icon(name, image, fmt, **options):
    output = BytesIO()
    image.save(output, format=fmt, **options)
    dest = ASSETS / name
    if not dest.exists() or dest.read_bytes() != output.getvalue():
        dest.write_bytes(output.getvalue())


def main():
    with Image.open(ASSETS / 'XYZ.png') as source:
        if source.width != source.height or source.width < max(SIZES):
            raise ValueError('Use a square icon source of at least 256 pixels')
        artwork = source.convert('RGB')
    mask = Image.new('L', artwork.size)
    w = artwork.width
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w-1, w-1), round(w*5/24), fill=255)
    frames = {}
    for size in SIZES:
        dims = (size, size)
        pic = artwork.resize(dims, Image.Resampling.LANCZOS)
        if size <= 48:
            pic = pic.filter(ImageFilter.UnsharpMask(radius=0.55, percent=55, threshold=3))
        pic.putalpha(mask.resize(dims, Image.Resampling.LANCZOS))
        frames[size] = pic
    write_icon('XYZ.ico', frames[256], 'ICO', sizes=[(n, n) for n in SIZES],
               append_images=[frames[n] for n in SIZES[:-1]])
    write_icon('small.png', frames[96], 'PNG', optimize=True)
    write_icon('avatar.png', frames[40], 'PNG', optimize=True)


if __name__ == '__main__':
    main()

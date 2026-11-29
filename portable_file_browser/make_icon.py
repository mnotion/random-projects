"""Generate a transparent white/gray FileBrowse Windows icon."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

SIZES = (16, 24, 32, 48, 64, 128, 256)
ROOT = Path(__file__).resolve().parent


def font_for(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
    )
    for candidate in candidates:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.truetype("DejaVuSans-Bold.ttf", size=size)


def render(size: int) -> Image.Image:
    scale = 4
    canvas = Image.new("RGBA", (size * scale, size * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    font = font_for(int(size * scale * 0.68))
    bounds = draw.textbbox((0, 0), "fb", font=font)
    width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
    x = (canvas.width - width) / 2 - bounds[0]
    y = (canvas.height - height) / 2 - bounds[1] - size * scale * 0.035
    outline = max(1, scale)
    draw.text((x, y), "f", font=font, fill="#FFFFFF",
              stroke_width=outline, stroke_fill="#4B5563")
    f_width = draw.textlength("f", font=font)
    draw.text((x + f_width - size * scale * 0.035, y), "b", font=font,
              fill="#9CA3AF", stroke_width=outline, stroke_fill="#4B5563")
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    icon = render(256)
    icon.save(ROOT / "FileBrowse.ico", format="ICO",
              sizes=[(size, size) for size in SIZES])
    print(f"Created {ROOT / 'FileBrowse.ico'}")

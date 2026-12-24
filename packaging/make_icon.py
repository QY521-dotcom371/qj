from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
SIZE = 1024
RED = (179, 71, 45, 255)
CREAM = (251, 249, 243, 255)


def make_icon() -> Image.Image:
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, SIZE - 1, SIZE - 1), radius=240, fill=RED)
    draw.rounded_rectangle(
        (88, 88, SIZE - 89, SIZE - 89),
        radius=176,
        outline=CREAM,
        width=32,
    )
    font = ImageFont.truetype(r"C:\Windows\Fonts\STSONG.TTF", 608)
    box = draw.textbbox((0, 0), "简", font=font)
    x = (SIZE - (box[2] - box[0])) / 2 - box[0]
    y = (SIZE - (box[3] - box[1])) / 2 - box[1]
    draw.text((x, y), "简", font=font, fill=CREAM)
    return image


def main() -> None:
    image = make_icon()
    image.save(ROOT / "qj-icon.png")
    image.save(
        ROOT / "qj.ico",
        format="ICO",
        sizes=[
            (16, 16),
            (24, 24),
            (32, 32),
            (48, 48),
            (64, 64),
            (128, 128),
            (256, 256),
        ],
    )
    print(ROOT / "qj.ico")


if __name__ == "__main__":
    main()

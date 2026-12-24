"""Generate a crisp multi-size app icon (app_icon.ico) for Windows-MCP Hub v2.0."""

from pathlib import Path
from PIL import Image, ImageDraw


def generate_icon(output_path: Path) -> Path:
    size = 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded dark navy/blue background
    draw.rounded_rectangle(
        [24, 24, size - 24, size - 24],
        radius=104,
        fill=(22, 27, 38, 255),
        outline=(59, 130, 246, 255),
        width=18,
    )

    # Subtle inner monitor frame (representing Windows desktop)
    draw.rounded_rectangle(
        [104, 118, size - 104, 344],
        radius=28,
        fill=(15, 19, 28, 255),
        outline=(96, 165, 250, 255),
        width=16,
    )

    # Monitor stand
    draw.rectangle([226, 344, 286, 388], fill=(96, 165, 250, 255))
    draw.rounded_rectangle([176, 382, 336, 408], radius=12, fill=(59, 130, 246, 255))

    # Stylised eye / lens inside monitor (representing visual AI assist)
    draw.ellipse([166, 174, 346, 288], outline=(16, 185, 129, 255), width=16)
    draw.ellipse([220, 195, 292, 267], fill=(16, 185, 129, 255))
    draw.ellipse([240, 211, 262, 233], fill=(255, 255, 255, 240))

    # Small corner Windows-like grid dots in top-left of screen
    dot_color = (59, 130, 246, 200)
    for r in range(2):
        for c in range(2):
            x = 128 + c * 18
            y = 140 + r * 18
            draw.rectangle([x, y, x + 12, y + 12], fill=dot_color)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(
        output_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    return output_path


if __name__ == "__main__":
    out = Path(__file__).parent / "assets" / "app_icon.ico"
    generate_icon(out)
    print(f"Generated icon: {out}")

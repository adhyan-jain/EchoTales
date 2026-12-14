"""Deterministic screen cards for source-provided on-screen text."""
from echotales.pipeline.pages.grammar_lettering import font
from PIL import Image, ImageDraw


def screen_card(text: str, width: int) -> Image.Image:
    """Render all of *text*, including explicit line breaks, in a system window."""
    f = font("reg", 23)
    available = width - 64
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for char in paragraph:
            if line and f.getlength(line + char) > available:
                lines.append(line)
                line = ""
            line += char
        lines.append(line)
    line_height = 31
    card = Image.new("RGB", (width, 60 + line_height * len(lines)), (222, 237, 249))
    d = ImageDraw.Draw(card)
    d.rectangle((2, 2, width - 3, card.height - 3), outline=(48, 96, 143), width=3)
    d.rectangle((3, 3, width - 4, 14), fill=(48, 96, 143))
    for i, line in enumerate(lines):
        d.text((32, 25 + i * line_height), line, font=f, fill=(20, 40, 62))
    return card

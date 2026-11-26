"""Рисует изображение российского госномера (PNG) для проверки распознавания номера по фото.

Запуск: .venv\\Scripts\\python scripts\\make_plate.py B418HK98 out.png
"""
import sys

import pymupdf

LAT2CYR = str.maketrans("ABEKMHOPCTYX", "АВЕКМНОРСТУХ")


def svg_plate(vid: str) -> str:
    v = vid.translate(LAT2CYR)
    letter1, digits, letters2, region = v[0], v[1:4], v[4:6], v[6:]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="226" viewBox="0 0 1040 226">
<rect x="4" y="4" width="1032" height="218" rx="18" fill="#fff" stroke="#000" stroke-width="8"/>
<line x1="780" y1="4" x2="780" y2="222" stroke="#000" stroke-width="6"/>
<text x="60" y="180" font-family="Arial" font-weight="bold" font-size="150">{letter1}</text>
<text x="170" y="180" font-family="Arial" font-weight="bold" font-size="190">{digits}</text>
<text x="540" y="180" font-family="Arial" font-weight="bold" font-size="150">{letters2}</text>
<text x="908" y="128" font-family="Arial" font-weight="bold" font-size="{110 if len(region) == 2 else 88}" text-anchor="middle">{region}</text>
<text x="908" y="200" font-family="Arial" font-weight="bold" font-size="44" text-anchor="middle">RUS</text>
</svg>"""


if __name__ == "__main__":
    vid, out = sys.argv[1], sys.argv[2]
    doc = pymupdf.open(stream=svg_plate(vid).encode("utf-8"), filetype="svg")
    doc[0].get_pixmap(dpi=96).save(out)
    print("saved", out)

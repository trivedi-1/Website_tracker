BLUE, GREEN, NAVY = "#237ABF", "#8CC440", "#052A52"

def word(ink, live_o=False):
    """Hand-built ZEMBO letters, 96 units tall."""
    o = (f'<path fill="{ink}" fill-rule="evenodd" d="M48 0a48 48 0 1 0 .01 0ZM48 19a29 29 0 1 1-.01 0Z"/>'
         + (f'<circle cx="48" cy="48" r="14" fill="{GREEN}"/>' if live_o else ""))
    return f'''<g fill="{ink}">
<path d="M0 0H68V18L23 78H68V96H0V78L45 18H0Z"/>
<path transform="translate(84)" d="M0 0H60V18H19V39H54V57H19V78H60V96H0Z"/>
<path transform="translate(160)" d="M0 96V0H21L45 40L69 0H90V96H72V32L51 66H39L18 32V96Z"/>
<path transform="translate(266)" fill-rule="evenodd" d="M0 0H42C57 0 66 9 66 24C66 35 61 42 54 45C64 48 70 57 70 70C70 86 59 96 43 96H0ZM19 18V38H39C45 38 48 34 48 28S45 18 39 18ZM19 56V78H42C48 78 51 74 51 67S48 56 42 56Z"/>
</g><g transform="translate(352)">{o}</g>'''          # width 448

def mark_a(top=BLUE, bottom=GREEN):   # two checks: two halves that make one Z
    return (f'<path fill="{top}" d="M0 0H96V24L57.36 54.91L43.32 37.35L60 24H0Z"/>'
            f'<path fill="{bottom}" d="M38.64 41.09L52.68 58.65L36 72H96V96H0V72Z"/>')

def mark_b(ink=BLUE):                 # check history: the dashboard's status dots spell Z
    pts = [(x, 0) for x in range(5)] + [(3, 1), (2, 2), (1, 3)] + [(x, 4) for x in range(5)]
    return "".join(f'<circle cx="{9+x*19.5}" cy="{9+y*19.5}" r="8.6" fill="{GREEN if (x,y)==(4,4) else ink}"/>' for x, y in pts)

def svg(w, h, body, bg=None):
    back = f'<rect width="{w}" height="{h}" fill="{bg}"/>' if bg else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{back}{body}</svg>'

def lockup(mark, ink, live_o=False):
    if mark is None:
        return word(ink, live_o), 448
    return f'{mark}<g transform="translate(130)">{word(ink)}</g>', 578

OPTIONS = {
  "a-two-checks": (lambda ink, dark: mark_a("#4AA3E6" if dark else BLUE), False),
  "b-check-history": (lambda ink, dark: mark_b("#fff" if dark else BLUE), False),
  "c-live-o": (None, True),
}
for name, (fn, live) in OPTIONS.items():
    for dark in (False, True):
        ink = "#fff" if dark else NAVY
        body, w = lockup(fn(ink, dark) if fn else None, ink, live)
        open(f"zembo-{name}{'-dark' if dark else ''}.svg", "w").write(svg(w, 96, body))

# comparison sheet
cells = ""
for i, (name, (fn, live)) in enumerate(OPTIONS.items()):
    y = i * 300
    for j, dark in enumerate((False, True)):
        x = j * 800; ink = "#fff" if dark else NAVY
        body, w = lockup(fn(ink, dark) if fn else None, ink, live)
        cells += (f'<rect x="{x}" y="{y}" width="800" height="300" fill="{NAVY if dark else "#fff"}"/>'
                  f'<g transform="translate({x+400-w*.8/2} {y+112}) scale(.8)">{body}</g>')
        icon = fn(ink, dark) if fn else (f'<path fill="{ink}" fill-rule="evenodd" d="M48 0a48 48 0 1 0 .01 0ZM48 19a29 29 0 1 1-.01 0Z"/><circle cx="48" cy="48" r="14" fill="{GREEN}"/>')
        cells += f'<g transform="translate({x+748} {y+250}) scale(.3)">{icon}</g>'
    cells += f'<text x="28" y="{y+42}" font-family="sans-serif" font-size="22" font-weight="700" fill="#7a8797">{"ABC"[i]}</text>'
    cells += f'<line x1="0" x2="1600" y1="{y}" y2="{y}" stroke="#c9d3df"/>'
open("options.svg", "w").write(svg(1600, 900, cells))

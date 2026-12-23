"""美股网页里的表：照几家排版公司的样子随机造一批，读回来和造的时候逐格比，哪一格的数、哪一列的期间都不许错。"""

import random

from researchlib.filings.sec_html import read

SPANS = ("Three Months Ended", "Six Months Ended", "Nine Months Ended")
NAMES = ("Net sales", "Cost of sales", "Other income/(expense), net", "Net income", "Total", "Greater China (1)")


def _made(rng: random.Random) -> dict:
    """一张表的真值：几列年份，上下叠着一两段，每段一个期间。"""
    years = [str(year) for year in rng.sample(range(2019, 2027), rng.choice((1, 2, 2, 3)))]
    nil = rng.choice("—–-")

    def figure() -> str:
        if rng.random() < 0.15:
            return rng.choice((nil, ""))
        body = f"{rng.randint(1, 10 ** rng.randint(1, 8)):,}"
        return f"({body})" if rng.random() < 0.25 else body

    def rows() -> list[tuple[str, list[str]]]:
        found = [(rng.choice(NAMES), [figure() for _ in years]) for _ in range(rng.randint(1, 6))]
        middle = [("Operating expenses:", [""] * len(years))] * (rng.random() < 0.3)
        return [*middle, *found, ("Total", [f"{rng.randint(1, 9999):,}" for _ in years])]

    return {"years": years, "month": rng.choice(("June 30,", "September 27,", "")),
            "blocks": [(span, rows()) for span in rng.sample(SPANS, rng.choice((1, 1, 2)))],
            "unit": rng.choice(("", "(In millions, except per-share amounts)")), "dollar": rng.random() < 0.5}


def _printed(table: dict, rng: random.Random) -> str:
    """一个数占四格：空着的、「$」、数、右括号。列名盖几格、行名前面缩进几格、空格子里写什么，各家不同。"""
    empty = f"<td>{rng.choice(('', '&nbsp;', '&#8203;'))}</td>"
    indent, cover, count = rng.choice((0, 0, 1)), rng.choice((1, 2, 3)), len(table["years"])
    over_label = rng.random() < 0.3

    def named(text: str, *, inside: bool = False) -> str:
        if indent and inside and rng.random() < 0.5:
            return f"{empty}<td>{text}</td>"
        return f'<td colspan="{indent + 1}">{text}</td>'

    out = [f'<tr><td colspan="{indent + 1 + 4 * count}">{table["unit"]}</td></tr>'] if table["unit"] else []
    for span, rows in table["blocks"]:
        said = f"{span} {table['month']}".strip()
        if not over_label:
            out.append(f'<tr>{named("")}{empty}<td colspan="{4 * count - 1}"><b>{said}</b></td></tr>')
        heads = ("{0}{0}<td>{1}</td>{0}", '{0}<td colspan="2">{1}</td>{0}', '{0}<td colspan="3">{1}</td>')[cover - 1]
        out.append(f"<tr>{named(said if over_label else '')}"
                   + "".join(heads.format(empty, year) for year in table["years"]) + "</tr>")
        for name, figures in rows:
            cells = ""
            for text in figures:
                dollar = "<td>$</td>" if text and table["dollar"] else empty
                closing = "<td>)</td>" if text.endswith(")") else empty
                cells += f"{empty}{dollar}" + (f"<td>{text.rstrip(')')}</td>" if text else empty) + closing
            out.append(f"<tr>{named(name, inside=True)}{cells}</tr>")
    return f"<html><body><table>{''.join(out)}</table></body></html>"


def _simple(table: dict, rng: random.Random) -> str:
    """一个数占一格，小标题横跨整张表。"""
    count = len(table["years"])
    out = []
    for span, rows in table["blocks"]:
        out.append(f'<tr><td>{table["unit"]}</td><td colspan="{count}">{span} {table["month"]}</td></tr>')
        out.append("<tr><td></td>" + "".join(f"<td>{year}</td>" for year in table["years"]) + "</tr>")
        for name, figures in rows:
            if not any(figures):
                out.append(f'<tr><td colspan="{count + 1}">{name}</td></tr>')
                continue
            signed = [f"${text}" if text and table["dollar"] else text for text in figures]
            out.append(f"<tr><td>{name}</td>" + "".join(f"<td>{text}</td>" for text in signed) + "</tr>")
    return f"<html><body><table>{''.join(out)}</table></body></html>"


def test_every_figure_lands_in_its_row_and_period():
    for seed in range(600):
        rng = random.Random(seed)
        made = _made(rng)
        page = (_simple if seed % 3 == 0 else _printed)(made, rng)
        tables = [block.table for block in read(page).filing.blocks]
        assert len(tables) == len(made["blocks"]), seed
        for table, (span, rows) in zip(tables, made["blocks"], strict=True):
            names, *body = table.rows
            assert len(names) == len(made["years"]) + 1, (seed, names)
            for year, name in zip(made["years"], names[1:], strict=True):
                said = f"{names[0]} {name}"
                assert span in said and made["month"] in said, (seed, names)
                assert [one for one in (*made["years"], *SPANS) if one in said] == [year, span], (seed, names)
            dollar = "$" if made["dollar"] else ""
            want = [[name, *(text and dollar + text for text in figures)] for name, figures in rows]
            assert body == want, (seed, body, want)

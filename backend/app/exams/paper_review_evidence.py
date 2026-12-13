"""Check the transcription before a second model call attempts to solve the question."""

import re

_QUANTITY = re.compile(r"业务量|寄递量|快递量|件数|\d\s*(?:万|亿)?件")
_MONEY = re.compile(r"收入|金额|\d\s*(?:万|亿)?元")
_COUNT_UNIT = re.compile(r"^(?:万|亿)?(?:件|份|笔)$")
_MONEY_UNIT = re.compile(r"^(?:万|亿)?元$")
_SHARED_MATERIAL = re.compile(r"(?:上述|上文|上表|上图|所给)(?:资料|材料|数据)|上[表图]")


def _text(value: object, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def check_transcript(
    raw: dict, number: int, anchor: int, pages: list[int],
) -> tuple[dict, str]:
    if raw.get("number") != number or raw.get("page") != anchor:
        return {}, "未能核对原题号和起始页。"
    if raw.get("complete") is not True:
        return {}, "原题、选项或共用材料尚未读全。"
    stem = _text(raw.get("stem"), 4000)
    raw_options = raw.get("options")
    options = {
        key: _text(raw_options.get(key), 600) for key in "ABCD"
    } if isinstance(raw_options, dict) else {}
    if not stem or len(options) != 4 or not all(options.values()):
        return {}, "题干或 A–D 选项尚未读全。"

    kind = raw.get("kind")
    material = _text(raw.get("material"), 12000)
    if kind not in ("text", "table", "chart"):
        return {}, "未能判断原题材料类型。"
    if kind == "chart" and not material:
        return {}, "图表系列、坐标或数据尚未读全。"
    if kind == "text" and _SHARED_MATERIAL.search(stem) and not material:
        return {}, "题干引用的共用材料尚未读全。"
    if kind == "text" and re.search(r"^\s*(?:问题[：:]\s*)?(?:根据)?(?:表中|图中)", stem):
        return {}, "题干引用了图表，请核对原页。"

    cells = []
    if kind == "table":
        raw_cells = raw.get("cells")
        if not isinstance(raw_cells, list) or not 1 <= len(raw_cells) <= 40:
            return {}, "表格未提取出可核对的取数。"
        seen = {}
        for item in raw_cells:
            if not isinstance(item, dict):
                return {}, "表格取数不完整。"
            cell = {key: _text(item.get(key), 200) for key in ("section", "row", "unit", "column", "value")}
            page = item.get("page")
            if type(page) is not int or page not in pages or not all(
                cell[key] for key in ("row", "unit", "column", "value")
            ):
                return {}, "表格取数缺少页码、行名、单位、列名或原值。"
            # A repeated row label can mean a different metric under another section.
            key = (page, cell["section"], cell["row"], cell["column"])
            value = (cell["unit"], cell["value"])
            if key in seen and seen[key] != value:
                return {}, "原表同一单元格的取数互相冲突。"
            if key not in seen:
                cells.append({**cell, "page": page})
                seen[key] = value
        wants_quantity = bool(_QUANTITY.search(stem))
        wants_money = bool(_MONEY.search(stem))
        quantity_rows = {cell["row"] for cell in cells if _COUNT_UNIT.fullmatch(cell["unit"]) or _QUANTITY.search(
            f"{cell['section']} {cell['row']}"
        )}
        money_rows = {cell["row"] for cell in cells if _MONEY_UNIT.fullmatch(cell["unit"]) or _MONEY.search(
            f"{cell['section']} {cell['row']}"
        )}
        collision = quantity_rows & money_rows
        if wants_quantity and not wants_money and money_rows and (not quantity_rows or collision):
            return {}, "题干问业务量或件数，提取的却是金额或收入，请重读单位和行分组。"
        if wants_money and not wants_quantity and quantity_rows and (not money_rows or collision):
            return {}, "题干问金额或收入，提取的却是业务量或件数，请重读单位和行分组。"

    return {"stem": stem, "options": options, "material": material, "cells": cells}, ""


def evidence_lines(transcript: dict) -> list[str]:
    return [
        f"PDF 第 {cell['page']} 页 · "
        f"{' / '.join(label for label in (cell['section'], cell['row']) if label)}"
        f"（{cell['unit']}） · {cell['column']} · {cell['value']}"
        for cell in transcript["cells"]
    ] or ([transcript["material"][:2000]] if transcript["material"] else [])

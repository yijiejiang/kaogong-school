"""Skill pack registry: list installed sources, import from a git repo or a URL."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Skill, SkillMastery

# 文件 → (科目, 模块, 知识点 id, 知识点名)
FILE_META: dict[str, tuple[str, str, str, str]] = {
    "ziliao-fenxi": ("行测", "资料分析", "xingce-ziliao", "资料分析"),
    "ziliao-susuan": ("行测", "资料分析", "xingce-ziliao-susuan", "速算技巧"),
    "ziliao-zonghe": ("行测", "资料分析", "xingce-ziliao", "资料分析"),
    "shuliang-guanxi": ("行测", "数量关系", "xingce-shuliang-yunsuan", "数学运算"),
    "shuliang-gongshi": ("行测", "数量关系", "xingce-shuliang-yunsuan", "数学运算"),
    "yanyu-lianjie": ("行测", "言语理解与表达", "xingce-yanyu", "言语理解与表达"),
    "yanyu-zhuanxiang": ("行测", "言语理解与表达", "xingce-yanyu", "言语理解与表达"),
    "yanyu-ciyu": ("行测", "言语理解与表达", "xingce-yanyu-luoji", "逻辑填空"),
    "panduan-tuili": ("行测", "判断推理", "xingce-panduan", "判断推理"),
    "panduan-tuxing": ("行测", "判断推理", "xingce-panduan-tuxing", "图形推理"),
    "panduan-guilv": ("行测", "判断推理", "xingce-panduan", "判断推理"),
    "changshi-panduan": ("行测", "常识判断", "xingce-changshi", "常识判断"),
    "shizheng-redian": ("行测", "常识判断", "xingce-changshi-zhengzhi", "政治常识"),
    "shenlun": ("申论", "申论", "shenlun", "申论"),
    "shenlun-biaoda": ("申论", "申论", "shenlun-zuowen", "文章写作"),
    "shenlun-sucai": ("申论", "申论", "shenlun-zuowen", "文章写作"),
    "strategy": ("行测", "答题策略", "", ""),
    "cuoti-muban": ("行测", "答题策略", "", ""),
    "beikao-jihua": ("行测", "备考规划", "", ""),
}

SKIP_FILES = {"zhenti-shili"}
NON_SKILL_STEMS = {
    "readme",
    "router",
    "index",
    "toc",
    "agents",
    "claude",
    "contributing",
    "license",
    "changelog",
    "template",
    "skill",
    "skills",
}

GENERIC_TITLES = {
    "解题步骤",
    "二级辨析",
    "总体策略",
    "蒙题技巧",
    "方法介绍",
    "常见题型",
    "高频考点",
    "易错点汇总",
    "真题示例",
    "提速训练路径",
    "配套速记口诀",
}

SECTION_RE = re.compile(r"^(#{2,3})\s+(.+)$")
NAMED_RE = re.compile(r"^(?:题型|方法|技巧|规律|示例)\s*\d+\s*[：:]\s*(.+)$")
DECIMAL_RE = re.compile(r"^\d+(?:\.\d+)+\s*(.+)$")
CN_RE = re.compile(r"^[一二三四五六七八九十]+\s*[、.．]\s*(.+)$")
TOPIC_RE = re.compile(r"\*\*识别\*\*\s*[：:]\s*(.+)")
BULLET_RE = re.compile(r"^[-*]\s+(.+)$")
TRAP_RE = re.compile(r"^[-*]\s*(?:易错|注意|陷阱)[：:]\s*(.+)")
EXAM_RE = re.compile(r"\*\*(?:怎么考|考查方式|题型特点|常见考法|出题形式)\*\*\s*[：:]\s*(.+)")
CJK_RE = re.compile(r"[一-鿿]")


_EXCLUDE_SPLIT_RE = re.compile(r"[,，、;；\n\r]+")


def _parse_exclude(value: str | list[str] | None) -> list[str]:
    if not value:
        return []
    raw_items = value if isinstance(value, list) else [value]
    terms: list[str] = []
    seen: set[str] = set()
    for raw in raw_items:
        for term in _EXCLUDE_SPLIT_RE.split(str(raw or "")):
            cleaned = term.strip().strip("\"'").strip()
            if not cleaned:
                continue
            key = cleaned.casefold()
            if key not in seen:
                seen.add(key)
                terms.append(cleaned)
    return terms


def filter_excluded(
    items: list[dict], exclude: str | list[str] | None = None
) -> tuple[list[dict], list[str]]:
    """Drop skills whose name, source file or summary matches any exclude term."""
    terms = _parse_exclude(exclude)
    if not terms:
        return items, []
    kept: list[dict] = []
    removed: list[str] = []
    for item in items:
        haystack = " ".join(
            str(item.get(key, ""))
            for key in ("name", "source_ref", "summary")
        ).casefold()
        if any(term.casefold() in haystack for term in terms):
            removed.append(str(item.get("name", "")))
        else:
            kept.append(item)
    return kept, removed


class SkillPackError(RuntimeError):
    pass


@dataclass
class ParsedSection:
    title: str
    level: int
    body: str
    parent: str = ""


def _clean_title(value: str) -> str:
    value = value.strip()
    value = re.sub(r"[*`]", "", value)
    return value.strip(" ：:。#")


def _section_title(raw: str, level: int) -> str | None:
    title = _clean_title(raw)
    if not title:
        return None
    for pattern in (NAMED_RE, DECIMAL_RE, CN_RE):
        match = pattern.match(title)
        if match:
            return _clean_title(match.group(1))
    if level >= 3:
        return title
    return None


def parse_sections(text: str) -> list[ParsedSection]:
    sections: list[ParsedSection] = []
    current: ParsedSection | None = None
    buffer: list[str] = []
    stack: dict[int, str] = {}

    def flush() -> None:
        nonlocal current, buffer
        if current is not None:
            current.body = "\n".join(buffer).strip()
            sections.append(current)
        buffer = []

    for line in text.splitlines():
        match = SECTION_RE.match(line)
        if not match:
            if current is not None:
                buffer.append(line)
            continue
        level = len(match.group(1))
        title = _section_title(match.group(2), level)
        if title is None:
            if current is not None:
                buffer.append(line)
            continue
        flush()
        parent = ""
        for parent_level in sorted(stack, reverse=True):
            if parent_level < level:
                parent = stack[parent_level]
                break
        for key in [k for k in stack if k >= level]:
            del stack[key]
        stack[level] = title
        current = ParsedSection(title=title, level=level, body="", parent=parent)
    flush()
    return sections


def _bullets(body: str, limit: int = 6) -> list[str]:
    items: list[str] = []
    for line in body.splitlines():
        match = BULLET_RE.match(line.strip())
        if not match:
            continue
        value = _clean_title(match.group(1))
        if len(value) < 4 or not CJK_RE.search(value):
            continue
        if value not in items:
            items.append(value[:200])
        if len(items) >= limit:
            break
    return items


def _summary(body: str, limit: int = 220) -> str:
    for line in body.splitlines():
        value = line.strip()
        if not value or value.startswith(("#", "|", "-", "*", ">", "```")):
            continue
        value = _clean_title(value)
        if len(value) >= 8:
            return value[:limit]
    return ""


def _signals(body: str) -> list[str]:
    match = TOPIC_RE.search(body)
    if not match:
        return []
    raw = _clean_title(match.group(1))
    parts = re.split(r"[、，,；;]", raw)
    return [
        item.strip().strip("“”\"'")
        for item in parts
        if 2 <= len(item.strip()) <= 30
    ][:5]


def _exam_patterns(body: str, limit: int = 3) -> list[str]:
    """提取「怎么考」这类描述。原文没写就返回空，不要拿文件名顶替。"""
    found: list[str] = []
    for match in EXAM_RE.finditer(body):
        value = _clean_title(match.group(1))
        if value and len(value) >= 6 and value not in found:
            found.append(value[:120])
        if len(found) >= limit:
            break
    return found


def _traps(body: str, limit: int = 4) -> list[str]:
    found: list[str] = []
    for line in body.splitlines():
        match = TRAP_RE.match(line.strip())
        if match:
            value = _clean_title(match.group(1))
            if value and value not in found:
                found.append(value[:200])
        if len(found) >= limit:
            break
    if not found and "易错" in body:
        found = _bullets(body.split("易错")[-1], limit)
    return found


def build_skills(source: Path) -> list[dict]:
    refs = source / "references"
    if not refs.is_dir():
        raise SkillPackError(
            "仓库里没有 references/ 目录，确认这是 huasheng13-skill 结构。"
        )
    skills: list[dict] = []
    for path in sorted(refs.glob("*.md")):
        stem = path.stem
        if stem in SKIP_FILES or stem.lower() in NON_SKILL_STEMS:
            continue
        subject, module, kp_id, kp_name = FILE_META.get(
            stem, ("行测", "其他", "", "")
        )
        text = path.read_text(encoding="utf-8")
        seen: set[str] = set()
        for section in parse_sections(text):
            title = section.title
            if len(title) < 2 or len(title) > 60 or title in seen:
                continue
            body = section.body
            if len(body) < 40:
                continue
            seen.add(title)

            summary = _summary(body)
            if re.search(r"\d\s{2,}\d", summary):
                summary = ""
                if not _bullets(body) and not _signals(body):
                    continue
            if title in GENERIC_TITLES and section.parent:
                title = f"{section.parent}·{title}"

            steps = _bullets(body)
            signals = _signals(body)
            if len(steps) < 2 and not signals and len(summary) < 25:
                continue

            skills.append(
                {
                    "name": title,
                    "subject": subject,
                    "module": module,
                    "knowledge_point_id": kp_id,
                    "knowledge_point_name": kp_name,
                    "summary": summary,
                    "steps": steps,
                    "signals": signals,
                    "pitfalls": _traps(body),
                    "exam_patterns": _exam_patterns(body),
                    "source_ref": f"{path.name}",
                }
            )
    return skills


def skill_id_for(source: str, item: dict) -> str:
    key = f"{source}|{item['source_ref']}|{item['module']}|{item['name']}"
    return f"skill-{source}-{hashlib.sha1(key.encode()).hexdigest()[:16]}"


async def apply_skills(
    db: AsyncSession,
    source_key: str,
    items: list[dict],
    *,
    replace_source: bool = True,
) -> dict:
    """Write parsed skills for one source, replacing its previous rows."""
    existing = {
        row.id: row
        for row in (
            await db.execute(
                select(Skill).where(Skill.source == source_key)
            )
        ).scalars()
    }
    if replace_source:
        for row in existing.values():
            if row.status != "rejected":
                await db.delete(row)
        await db.flush()
        existing = {}

    created = 0
    kept = 0
    for item in items:
        sid = skill_id_for(source_key, item)
        row = existing.get(sid)
        if row is None:
            row = Skill(
                id=sid,
                normalized_name=(
                    f"{source_key}:{item['source_ref']}|"
                    f"{item['module']}|{item['name']}"
                )[:128],
                status="approved",
            )
            db.add(row)
            created += 1
        else:
            kept += 1
        row.name = item["name"][:128]
        row.subject = item["subject"]
        row.module = item["module"][:64]
        row.knowledge_point_id = item["knowledge_point_id"]
        row.knowledge_point_name = item["knowledge_point_name"]
        row.summary = item["summary"]
        row.steps_json = json.dumps(item["steps"], ensure_ascii=False)
        row.pitfalls_json = json.dumps(item["pitfalls"], ensure_ascii=False)
        row.signals_json = json.dumps(item["signals"], ensure_ascii=False)
        # 这里原来塞的是「来源文件名」，不是考法内容——前端显示成
        # 「怎么考：huasheng13:shizheng-redian.md」这种无意义文本。
        # 解析器没提取到考法就留空，前端按「暂无」处理。
        row.exam_patterns_json = json.dumps(
            item.get("exam_patterns") or [], ensure_ascii=False
        )
        row.source = source_key
        row.source_ref = item["source_ref"]
        row.confidence = 0.9
        row.status = "approved"
    await db.commit()
    return {"created": created, "kept": kept, "total": len(items)}


def clone_repo(url: str, target: Path, timeout: int = 300) -> Path:
    stripped = url.strip()
    if not re.match(r"^(https|git|ssh)://|^git@", stripped):
        raise SkillPackError("只支持 http(s) 或 git 协议的仓库地址。")
    try:
        result = subprocess.run(
            ["git", "clone", "--depth", "1", stripped, str(target)],
            capture_output=True,
            check=False,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise SkillPackError("本机没有 git，无法拉取技能仓库。") from exc
    except subprocess.TimeoutExpired as exc:
        raise SkillPackError("拉取技能仓库超时。") from exc
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[:300]
        raise SkillPackError(f"拉取失败：{detail}")
    return target


async def import_from_repo(
    db: AsyncSession,
    repo_url: str,
    *,
    source_key: str = "huasheng13",
    module: str = "",
    exclude: str | list[str] | None = None,
) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="skillpack-"))
    try:
        clone_repo(repo_url, tmp / "repo")
        items = await asyncio.to_thread(build_skills, tmp / "repo")
        if module:
            subject = "申论" if module == "申论" else "行测"
            items = [
                {
                    **item,
                    "subject": subject,
                    "module": module[:64],
                    "knowledge_point_id": (
                        item["knowledge_point_id"]
                        if item["module"] == module
                        else ""
                    ),
                    "knowledge_point_name": (
                        item["knowledge_point_name"]
                        if item["module"] == module
                        else ""
                    ),
                }
                for item in items
            ]
        items, removed = filter_excluded(items, exclude)
        if not items:
            raise SkillPackError("仓库里没有解析出技能，或全部被排除条件过滤。")
        result = await apply_skills(db, source_key, items)
        return {
            "source": source_key,
            "repo": repo_url,
            "skills": [item["name"] for item in items[:20]],
            "excluded": len(removed),
            "excluded_skills": removed[:20],
            **result,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = next(
        (index for index in range(1, len(lines)) if lines[index].strip() == "---"),
        None,
    )
    if end is None:
        return {}, text
    meta: dict[str, str] = {}
    key = ""
    block: list[str] = []
    folded = False

    def flush() -> None:
        nonlocal key, block
        if key:
            meta[key] = (" " if folded else "\n").join(block).strip()
        key = ""
        block = []

    for raw in lines[1:end]:
        match = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", raw)
        if match and not raw[:1].isspace():
            flush()
            key = match.group(1).lower()
            folded = False
            value = match.group(2).strip()
            if value in {">", ">-", "|", "|-"}:
                folded = value.startswith(">")
            elif value:
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                meta[key] = value
                key = ""
        elif key:
            block.append(raw.strip())
    flush()
    return meta, "\n".join(lines[end + 1 :])


def _generic_steps(body: str, limit: int = 12) -> list[str]:
    numbered = []
    bullets = []
    for line in body.splitlines():
        item = line.strip()
        numbered_match = re.match(r"^\d+[.)、]\s+(.+)$", item)
        bullet_match = re.match(r"^[-*+]\s+(.+)$", item)
        if numbered_match:
            numbered.append(_clean_title(numbered_match.group(1))[:240])
        elif bullet_match:
            bullets.append(_clean_title(bullet_match.group(1))[:240])
    steps = numbered or bullets
    if not steps:
        for line in body.splitlines():
            value = line.strip()
            if (
                value
                and not value.startswith(("#", "|", "```", "---"))
                and len(value) >= 12
            ):
                steps.append(_clean_title(value)[:240])
            if len(steps) >= limit:
                break
    return [item for item in steps if item][:limit]


def _generic_pitfalls(body: str, limit: int = 4) -> list[str]:
    found = []
    for line in body.splitlines():
        match = re.match(r"^[-*+]\s+(.+)$", line.strip())
        if not match:
            continue
        value = _clean_title(match.group(1))
        if any(token in value for token in ("注意", "易错", "陷阱", "避免", "不要")):
            found.append(value[:240])
        if len(found) >= limit:
            break
    return found


_MODULE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("资料分析", ("资料分析", "速算", "abrx", "增长率", "比重", "基期", "现期", "截位", "份数法")),
    ("数量关系", ("数量关系", "数量", "数学运算", "牛吃草", "工程问题", "行程问题", "概率", "排列组合")),
    ("言语理解与表达", ("言语理解与表达", "言语理解", "言语", "片段阅读", "逻辑填空", "语句表达", "成语", "主旨")),
    ("判断推理", ("判断推理", "图推", "图形推理", "逻辑判断", "定义判断", "类比推理", "判断")),
    ("常识判断", ("常识判断", "常识", "政治理论", "时政", "法律常识", "政治常识")),
    ("申论", ("申论", "归纳概括", "综合分析", "提出对策", "文章写作", "大作文", "公文")),
]


def _module_scores(text: str) -> dict[str, int]:
    lowered = text.lower()
    scores: dict[str, int] = {}
    for module, keywords in _MODULE_KEYWORDS:
        score = 0
        for keyword in keywords:
            token = keyword.lower()
            if token and token in lowered:
                score += len(token)
        if score:
            scores[module] = score
    return scores


def _module_from_text(text: str) -> tuple[str, str]:
    scores = _module_scores(text)
    if not scores:
        return "行测", "其他"
    module = max(scores, key=lambda key: scores[key])
    return ("申论" if module == "申论" else "行测"), module


def _infer_module(name: str, description: str, body: str) -> tuple[str, str]:
    """优先看技能名/简介，正文只作较低权重参考，避免被正文里的词带偏。"""
    scored: dict[str, int] = {}
    for source, weight in ((f"{name} {description}", 5), (body[:4000], 1)):
        for module, score in _module_scores(source).items():
            scored[module] = scored.get(module, 0) + score * weight
    if not scored:
        return "行测", "其他"
    module = max(scored, key=lambda key: scored[key])
    return ("申论" if module == "申论" else "行测"), module


def _markdown_skill(path: Path, root: Path, module: str = "") -> dict | None:
    text = path.read_text(encoding="utf-8")
    meta, body = _split_frontmatter(text)
    fallback_name = path.parent.name if path.name.lower() == "skill.md" else path.stem
    name = (meta.get("name") or fallback_name).strip()[:128]
    description = " ".join((meta.get("description") or "").split())
    if description.startswith(">"):
        description = description.lstrip("> ").strip()
    if not description:
        for line in body.splitlines():
            value = line.strip()
            if value and not value.startswith(("#", "|", "```", "---")):
                description = value.lstrip("> ").strip()
                break
    if not name or (not description and not body.strip()):
        return None
    if module:
        subject = "申论" if module == "申论" else "行测"
        module_name = module
        kp_id = kp_name = ""
    else:
        filename_hint = (
            path.parent.name if path.name.lower() == "skill.md" else path.stem
        )
        subject, module_name = _infer_module(
            f"{name} {filename_hint}", description, body
        )
        kp_id, kp_name = "", ""
    try:
        source_ref = str(path.relative_to(root))
    except ValueError:
        source_ref = path.name
    return {
        "name": name[:128],
        "subject": subject,
        "module": module_name[:64],
        "knowledge_point_id": kp_id,
        "knowledge_point_name": kp_name,
        "summary": description[:1000],
        "steps": _generic_steps(body),
        "signals": [],
        "pitfalls": _generic_pitfalls(body),
        "exam_patterns": [],
        "source_ref": source_ref[:255],
    }


def _resolve_local_path(path_value: str) -> Path:
    text = str(path_value or "").strip().strip("\"'")
    if not text:
        raise SkillPackError("请提供本机技能目录或文件路径。")
    raw = Path(os.path.expandvars(os.path.expanduser(text)))
    candidates = [raw]
    if not raw.is_absolute():
        backend_dir = Path(__file__).resolve().parents[2]
        candidates.extend([backend_dir / raw, backend_dir.parent / raw])
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.exists():
            return resolved
    raise SkillPackError(f"技能路径不存在：{text}")


def _is_skill_markdown(path: Path) -> bool:
    stem = path.stem.lower()
    if path.name.lower() == "skill.md":
        return True
    return not (stem in NON_SKILL_STEMS or stem.startswith((".", "_")))


def _load_items_from_path(path: Path, *, module: str = "") -> list[dict]:
    if not path.is_dir():
        raise SkillPackError("技能路径应为目录。")
    if path.name == "references":
        items = build_skills(path.parent)
    elif (path / "references").is_dir():
        items = build_skills(path)
    else:
        skill_files = (
            [path / "SKILL.md"]
            if (path / "SKILL.md").is_file()
            else sorted(
                p
                for p in path.rglob("SKILL.md")
                if p.is_file()
                and not any(
                    part.startswith(".")
                    for part in p.relative_to(path).parts
                )
            )
        )
        if not skill_files:
            skill_files = sorted(
                p for p in path.glob("*.md") if p.is_file() and _is_skill_markdown(p)
            )
        if not skill_files:
            raise SkillPackError(
                "目录里没有 references/*.md，也没有 SKILL.md 或 Markdown 技能文件。"
            )
        items = []
        for file in skill_files:
            item = _markdown_skill(file, path, module=module)
            if item is not None:
                items.append(item)
    if module:
        subject = "申论" if module == "申论" else "行测"
        adjusted = []
        for item in items:
            updated = dict(item)
            if updated.get("module") != module:
                updated["knowledge_point_id"] = ""
                updated["knowledge_point_name"] = ""
            updated["module"] = module[:64]
            updated["subject"] = subject
            adjusted.append(updated)
        items = adjusted
    if not items:
        raise SkillPackError("路径里没有解析出可用技能，检查目录结构和 Markdown 格式。")
    return items


def build_skills_from_path(
    path: Path, *, module: str = "", exclude: str | list[str] | None = None
) -> list[dict]:
    items = _load_items_from_path(path, module=module)
    kept, removed = filter_excluded(items, exclude)
    if not kept:
        raise SkillPackError(
            f"匹配排除条件的 {len(removed)} 个技能已全部剔除，没有可导入的技能。"
        )
    return kept


async def _match_existing_source(
    db: AsyncSession, fallback_key: str, items: list[dict]
) -> str:
    """Reuse an existing source when the same files are imported again.

    This lets a re-import (e.g. with new exclude terms) replace the previous
    rows instead of creating a second source with near-identical skills.
    """
    refs = {
        str(item.get("source_ref", ""))
        for item in items
        if str(item.get("source_ref", "")).strip()
    }
    if not refs:
        return fallback_key
    rows = (await db.execute(select(Skill.source, Skill.source_ref))).all()
    existing_refs: dict[str, set[str]] = {}
    for source, ref in rows:
        key = source or ""
        if key:
            existing_refs.setdefault(key, set()).add(ref or "")
    best = ""
    best_overlap = 0
    for source, source_refs in existing_refs.items():
        overlap = len(refs & source_refs)
        if overlap > best_overlap:
            best, best_overlap = source, overlap
    if (
        best
        and best_overlap * 5 >= len(refs) * 4
        and best_overlap * 2 >= len(existing_refs[best])
    ):
        return best
    return fallback_key


async def import_from_path(
    db: AsyncSession,
    path_value: str,
    *,
    source_key: str = "",
    module: str = "",
    exclude: str | list[str] | None = None,
) -> dict:
    path = _resolve_local_path(path_value)
    if path.is_file():
        if path.suffix.lower() != ".md":
            raise SkillPackError("只支持 .md 技能文件或技能目录。")
        item = _markdown_skill(path, path.parent, module=module)
        items = [item] if item is not None else []
        if module and items:
            subject = "申论" if module == "申论" else "行测"
            if items[0].get("module") != module:
                items[0]["knowledge_point_id"] = ""
                items[0]["knowledge_point_name"] = ""
            items[0].update({"subject": subject, "module": module[:64]})
    else:
        items = await asyncio.to_thread(_load_items_from_path, path, module=module)
    items = await asyncio.to_thread(_load_items_from_path, path, module=module)
    items, removed = filter_excluded(items, exclude)
    if not items:
        detail = (
            f"匹配排除条件的 {len(removed)} 个技能已全部剔除"
            if removed
            else "没有解析出可用技能"
        )
        raise SkillPackError(f"{detail}，检查目录结构和 Markdown 格式。")
    if path.is_file():
        fallback = path.stem
    elif path.name == "references":
        fallback = path.parent.name
    else:
        fallback = path.name
    if (source_key or "").strip():
        key = sanitize_source_key(source_key, fallback or "local-skills")
    else:
        fallback_key = sanitize_source_key("", fallback or "local-skills")
        key = await _match_existing_source(db, fallback_key, items)
    result = await apply_skills(db, key, items)
    return {
        "source": key,
        "label": source_label(key),
        "path": str(path),
        "skills": [item["name"] for item in items[:20]],
        "excluded": len(removed),
        "excluded_skills": removed[:20],
        **result,
    }


def install_builtin(tmp: Path) -> Path:
    """Copy the bundled skill pack into a temp dir for parsing."""
    # 内置技能包放在 backend/skillpacks/，不放在 data/（data 目录不入库）
    builtin = (
        Path(__file__).resolve().parent.parent.parent
        / "skillpacks"
        / "huasheng13"
    )
    if not builtin.is_dir():
        raise SkillPackError("内置技能包不存在。")
    target = tmp / "repo"
    shutil.copytree(builtin, target)
    return target


async def install_builtin_pack(
    db: AsyncSession,
    *,
    exclude: str | list[str] | None = None,
) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="skillpack-"))
    try:
        repo = install_builtin(tmp)
        items = await asyncio.to_thread(build_skills, repo)
        items, removed = filter_excluded(items, exclude)
        if not items:
            raise SkillPackError("内置技能包没有可用技能，或全部被排除条件过滤。")
        result = await apply_skills(db, "huasheng13", items)
        return {
            "source": "huasheng13",
            "repo": "builtin",
            "skills": [item["name"] for item in items[:20]],
            "excluded": len(removed),
            "excluded_skills": removed[:20],
            **result,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def list_sources(db: AsyncSession) -> list[dict]:
    rows = list((await db.execute(select(Skill))).scalars())
    grouped: dict[str, dict] = {}
    for row in rows:
        key = row.source or "manual"
        entry = grouped.setdefault(
            key,
            {
                "source": key,
                "count": 0,
                "modules": set(),
                "refs": set(),
                "last_updated": None,
            },
        )
        entry["count"] += 1
        if row.module:
            entry["modules"].add(row.module)
        if row.source_ref:
            entry["refs"].add(row.source_ref)
        stamp = row.updated_at
        if stamp and (entry["last_updated"] is None or stamp > entry["last_updated"]):
            entry["last_updated"] = stamp
    result = []
    for entry in grouped.values():
        result.append(
            {
                "source": entry["source"],
                "label": SOURCE_LABELS.get(entry["source"], entry["source"]),
                "count": entry["count"],
                "modules": sorted(entry["modules"]),
                "file_count": len(entry["refs"]),
                "last_updated": (
                    entry["last_updated"].isoformat()
                    if entry["last_updated"]
                    else None
                ),
            }
        )
    result.sort(key=lambda item: item["count"], reverse=True)
    return result


async def delete_skill_entry(db: AsyncSession, ref: str) -> dict:
    target = (ref or "").strip()
    if not target:
        raise SkillPackError("请提供要删除的技能名称或 ID。")
    skill = await db.get(Skill, target)
    if skill is None:
        rows = list((await db.execute(select(Skill))).scalars())
        exact = [row for row in rows if row.name == target]
        if len(exact) > 1:
            detail = "、".join(
                f"{row.name}（{row.source or 'manual'}/{row.id}）"
                for row in exact[:5]
            )
            raise SkillPackError(f"存在多个同名技能：{detail}；请改用技能 ID 删除。")
        if exact:
            skill = exact[0]
        else:
            needle = target.casefold()
            partial = [
                row
                for row in rows
                if needle in row.name.casefold()
                or needle in (row.source_ref or "").casefold()
            ]
            if not partial:
                raise SkillPackError(f"没有找到技能「{target}」。")
            if len(partial) > 1:
                detail = "、".join(row.name for row in partial[:8])
                raise SkillPackError(
                    f"匹配到 {len(partial)} 个技能（{detail}），请给出更完整的名称或 ID。"
                )
            skill = partial[0]
    payload = {
        "id": skill.id,
        "name": skill.name,
        "source": skill.source,
        "source_ref": skill.source_ref,
    }
    await db.execute(
        delete(SkillMastery).where(SkillMastery.skill_id == skill.id)
    )
    await db.delete(skill)
    await db.commit()
    return payload


async def delete_skill_source(db: AsyncSession, source: str) -> dict:
    target = (source or "").strip()
    if not target:
        raise SkillPackError("请提供要删除的技能来源名称。")
    rows = list((await db.execute(select(Skill))).scalars())
    by_source: dict[str, list[Skill]] = {}
    for row in rows:
        by_source.setdefault(row.source or "manual", []).append(row)
    key = target if target in by_source else ""
    if not key:
        label_exact = [
            candidate
            for candidate in by_source
            if source_label(candidate).casefold() == target.casefold()
        ]
        if len(label_exact) == 1:
            key = label_exact[0]
    if not key:
        needle = target.casefold()
        matches = [
            candidate
            for candidate in by_source
            if needle in candidate.casefold()
            or needle in source_label(candidate).casefold()
        ]
        if len(matches) > 1:
            detail = "、".join(matches[:8])
            raise SkillPackError(
                f"匹配到多个技能来源（{detail}），请给出完整来源名称。"
            )
        if matches:
            key = matches[0]
    if not key:
        raise SkillPackError(f"没有找到技能来源「{target}」。")
    ids = [row.id for row in by_source[key]]
    await db.execute(delete(SkillMastery).where(SkillMastery.skill_id.in_(ids)))
    source_values = [key] if key != "manual" else ["manual", ""]
    await db.execute(delete(Skill).where(Skill.source.in_(source_values)))
    await db.commit()
    return {
        "source": key,
        "label": source_label(key),
        "deleted": len(ids),
    }


SOURCE_LABELS = {
    "huasheng13": "花生十三体系",
    "manual": "对话中新增",
    "extraction": "资料自动抽取",
}


def source_label(key: str) -> str:
    key = (key or "manual").strip()
    return SOURCE_LABELS.get(key, key or "manual")


_NUMERIC_AUTHOR_RE = re.compile(
    r"^\d{1,3}\s*[-_—–.]\s*([^-_—–.]+?)\s*[-_—–.]\s*.+$"
)


def source_author_from_ref(source_ref: str) -> str:
    """Parse the author from filenames like `01-白鹭-申论结构主义.md`."""
    filename = re.split(r"[/\\]", str(source_ref or ""))[-1]
    stem = re.sub(r"\.(md|markdown)$", "", filename, flags=re.IGNORECASE)
    match = _NUMERIC_AUTHOR_RE.match(stem)
    return match.group(1).strip() if match else ""


def skill_source_label(source: str, source_ref: str = "") -> str:
    key = (source or "manual").strip()
    if key == "extraction":
        titles = [
            part.strip()
            for part in re.split(r"[；;]", source_ref or "")
            if part.strip()
        ]
        if titles:
            return "、".join(titles)
        return SOURCE_LABELS["extraction"]
    label = source_label(key)
    if key not in {"", "manual"}:
        author = source_author_from_ref(source_ref)
        if author:
            return author
    return label


def sanitize_source_key(value: str, fallback: str = "custom-pack") -> str:
    value = (value or "").strip()
    value = re.sub(r"[^\w.\-一-鿿]+", "-", value)
    value = value.strip("-._")[:48]
    if value in SOURCE_LABELS:
        value = f"{value}-pack"
    return value or fallback


def source_key_from_repo(repo_url: str) -> str:
    name = repo_url.rstrip("/").split("/")[-1]
    name = name.removesuffix(".git")
    return sanitize_source_key(name, "custom-pack")


def known_packs() -> list[dict]:
    return [
        {
            "key": "huasheng13",
            "label": "花生十三体系",
            "repo": "https://github.com/WangJunqing-coder/huasheng13-skill",
            "description": "行测六大模块 + 申论 + 答题策略 + 备考规划，约 230 项技能。",
            "builtin": True,
        }
    ]

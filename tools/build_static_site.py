#!/usr/bin/env python
"""Build a small static index for browsing course resources."""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote


COURSE_ROOT_NAME = "课程目录"
SITE_DATA_DIR = Path("site") / "data"
STANDARD_CATEGORIES = ("复习资料", "历年试题", "作业", "教材")
REPOSITORY_BLOB_ROOT = "https://github.com/Xovee/uestc-course/blob/main"
GITZIP_ROOT = "https://xovee.github.io/gitzip/?https://github.com/Xovee/uestc-course/tree/main"


def repo_root_from_script() -> Path:
    return Path(__file__).resolve().parents[1]


def build_site_index(repo_root: Path) -> dict[str, Any]:
    course_root = repo_root / COURSE_ROOT_NAME
    courses = []
    resources = []
    for course_dir in course_dirs(course_root):
        course_resources = []
        category_counts = {category: 0 for category in STANDARD_CATEGORIES}
        for category in STANDARD_CATEGORIES:
            category_dir = course_dir / category
            readme = category_dir / "README.md"
            if not readme.exists():
                continue
            rows = readme_file_rows(readme)
            file_candidates = local_resource_candidates(category_dir)
            for row in rows:
                resource = resource_from_row(repo_root, course_dir.name, category, category_dir, row, file_candidates)
                resources.append(resource)
                course_resources.append(resource)
                category_counts[category] += 1
        courses.append(
            {
                "name": course_dir.name,
                "path": relative_posix(course_dir, repo_root),
                "resource_count": len(course_resources),
                "category_counts": category_counts,
                "github_url": github_url(relative_posix(course_dir, repo_root)),
                "download_url": gitzip_url(relative_posix(course_dir, repo_root)),
            }
        )
    return {
        "schema_version": 1,
        "course_count": len(courses),
        "resource_count": len(resources),
        "categories": list(STANDARD_CATEGORIES),
        "courses": sorted(courses, key=lambda course: course["name"]),
        "resources": sorted(resources, key=resource_sort_key),
    }


def course_dirs(course_root: Path) -> list[Path]:
    if not course_root.exists():
        return []
    return sorted(
        path
        for path in course_root.iterdir()
        if path.is_dir() and not path.name.startswith("0-")
    )


def readme_file_rows(readme_path: Path) -> list[dict[str, str]]:
    lines = readme_path.read_text(encoding="utf-8-sig").splitlines()
    return [
        {key: cells[i] if i < len(cells) else "" for i, key in enumerate(normalized_headers(headers))}
        for _, _, _, headers, cells in iter_file_rows(lines)
    ]


def iter_file_rows(lines: list[str]) -> Iterator[tuple[int, int, int, list[str], list[str]]]:
    """Yield one-based table, header line and row line plus the original columns."""
    for number, (header, separator, headers) in enumerate(find_file_tables(lines), 1):
        for index in range(separator + 1, len(lines)):
            if "|" not in lines[index]:
                break
            # Adjacent tables can use different columns or list online resources.
            if index + 1 < len(lines) and is_separator_row(lines[index + 1]):
                break
            yield number, header + 1, index + 1, headers, split_table_row(lines[index])


def split_table_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [cell.strip() for cell in line.split("|")]


def is_separator_row(line: str) -> bool:
    cells = split_table_row(line)
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", cell.strip()) for cell in cells)


def normalized_headers(headers: list[str]) -> list[str]:
    return [re.sub(r"\s+", "", header) for header in headers]


def find_file_table(lines: list[str]) -> tuple[int, int, list[str]] | None:
    tables = find_file_tables(lines)
    return tables[0] if tables else None


def find_file_tables(lines: list[str]) -> list[tuple[int, int, list[str]]]:
    tables = []
    for index in range(len(lines) - 1):
        if "|" not in lines[index] or not is_separator_row(lines[index + 1]):
            continue
        headers = split_table_row(lines[index])
        if "文件名" in normalized_headers(headers):
            tables.append((index, index + 1, headers))
    return tables


ResourceCandidates = dict[tuple[str, str], list[Path]]


def local_resource_candidates(category_dir: Path) -> ResourceCandidates:
    candidates: ResourceCandidates = {}
    if not category_dir.exists():
        return candidates
    for child in sorted(category_dir.iterdir(), key=lambda path: path.name):
        if child.name.casefold() == "readme.md":
            continue
        candidates.setdefault(("name", child.name), []).append(child)
        keys = {normalized_resource_key(child.name)}
        if child.is_file():
            candidates.setdefault(("stem", child.stem), []).append(child)
            keys.add(normalized_resource_key(child.stem))
        for key in keys - {""}:
            candidates.setdefault(("normalized", key), []).append(child)
    return candidates


def matching_resources(name: str, file_type: str, candidates: ResourceCandidates) -> list[Path]:
    """Keep all ties at the best match level so the caller can report ambiguity."""
    exact = candidates.get(("name", name))
    if exact:
        return exact
    stems = candidates.get(("stem", name))
    if not stems:
        return candidates.get(("normalized", normalized_resource_key(name)), [])

    # One row can explicitly list several editions of the same resource.
    # Honor the first format only when the whole list maps one-to-one.
    if len(stems) > 1 and "、" in file_type:
        formats = [part.strip().casefold() for part in file_type.split("、")]
        aliases = {".doc": "word", ".docx": "word", ".md": "markdown", ".pptx": "ppt"}
        by_format = {}
        for path in stems:
            suffix = path.suffix.casefold()
            by_format[aliases.get(suffix, suffix.lstrip("."))] = path
        if len(stems) == len(by_format) == len(formats) and set(formats) == set(by_format):
            return [by_format[formats[0]]]
    return stems


def resource_from_row(
    repo_root: Path,
    course: str,
    category: str,
    category_dir: Path,
    row: dict[str, str],
    file_candidates: ResourceCandidates,
) -> dict[str, Any]:
    raw_name = row.get("文件名", "").strip()
    display_name, markdown_url = extract_markdown_link(raw_name)
    display_name = display_name or raw_name
    matches = matching_resources(display_name, row.get("文件类型", ""), file_candidates)
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise ValueError(f"{category_dir}/README.md: “{display_name}”匹配到多个资源：{names}")
    candidate = matches[0] if matches else None
    path = relative_posix(candidate, repo_root) if candidate else ""
    source_text, source_url = extract_markdown_link(row.get("来源", ""))
    remark_text, remark_url = extract_markdown_link(row.get("备注", ""))
    url = markdown_url or source_url or remark_url or (github_url(path) if path else github_url(relative_posix(category_dir, repo_root)))
    return {
        "course": course,
        "category": category,
        "name": markdown_plain_text(display_name),
        "path": path,
        "url": url,
        "is_local": bool(path),
        "source": markdown_plain_text(source_text or row.get("来源", "")),
        "author": markdown_plain_text(row.get("作者", "")),
        "file_type": markdown_plain_text(row.get("文件类型", "")),
        "file_size": markdown_plain_text(row.get("文件大小", "")),
        "updated_at": markdown_plain_text(row.get("最近更新时间", "")),
        "remark": markdown_plain_text(remark_text or row.get("备注", "")),
    }


def extract_markdown_link(value: str) -> tuple[str, str]:
    match = re.search(r"\[([^\]]+)\]\(([^)]+)\)", value)
    if not match:
        return value.strip(), ""
    return match.group(1).strip(), match.group(2).strip()


def markdown_plain_text(value: str) -> str:
    value = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", value)
    value = value.replace("<br>", " ").replace("<br/>", " ").replace("<br />", " ")
    value = value.replace("|", "/")
    return " ".join(value.split())


def normalized_resource_key(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", value).casefold()


def resource_sort_key(resource: dict[str, Any]) -> tuple[str, int, str]:
    category_rank = {category: index for index, category in enumerate(STANDARD_CATEGORIES)}
    return (resource["course"], category_rank.get(resource["category"], 99), resource["name"])


def relative_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def github_url(path: str) -> str:
    return f"{REPOSITORY_BLOB_ROOT}/{quote(path, safe='/()[]-_.~')}"


def gitzip_url(path: str) -> str:
    return f"{GITZIP_ROOT}/{quote(path, safe='/()[]-_.~')}"


def write_site_index(repo_root: Path, output: Path) -> dict[str, Any]:
    index = build_site_index(repo_root)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return index


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=repo_root_from_script())
    parser.add_argument("--output", type=Path, default=repo_root_from_script() / SITE_DATA_DIR / "resources.json")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    index = write_site_index(args.root.resolve(), args.output)
    print(f"Built {index['course_count']} courses and {index['resource_count']} resources at {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

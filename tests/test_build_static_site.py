from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "build_static_site.py"
SPEC = importlib.util.spec_from_file_location("build_static_site", SCRIPT)
assert SPEC and SPEC.loader
site_builder = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = site_builder
SPEC.loader.exec_module(site_builder)


class BuildStaticSiteTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.course_root = self.root / "课程目录"
        self.course_root.mkdir()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def make_review(self, rows: list[str], files: list[str]) -> Path:
        folder = self.course_root / "高级计算机结构" / "复习资料"
        folder.mkdir(parents=True)
        (folder / "README.md").write_text(
            "文件名|文件类型\n---|---\n" + "\n".join(rows) + "\n", encoding="utf-8"
        )
        for name in files:
            (folder / name).touch()
        return folder

    def test_preserves_punctuation_before_normalizing_in_either_directory_order(self) -> None:
        files = ["高级计算机系统结构-课程总结.doc", "高级计算机系统结构课程总结.ppt"]
        folder = self.make_review([f"{Path(name).stem}|PPT" for name in files], files)
        iterdir = Path.iterdir
        for reverse in (True, False):
            def ordered(path):
                if path == folder:
                    return iter(sorted(iterdir(path), reverse=reverse))
                return iterdir(path)

            with self.subTest(reverse=reverse), patch.object(Path, "iterdir", ordered):
                rows = site_builder.build_site_index(self.root)["resources"]
                self.assertEqual(len(rows), 2)
                for row in rows:
                    expected = next(name for name in files if Path(name).stem == row["name"])
                    self.assertEqual(Path(row["path"]).name, expected)
                    self.assertEqual(row["url"], site_builder.github_url(row["path"]))

    def test_full_name_and_unique_fallback_and_dotted_folder(self) -> None:
        folder = self.make_review(
            ["总结.md|Markdown", "课-程测试|PDF", "实验.1|Folder", "实验|Folder", "！|TXT"],
            ["总结.md", "总结.docx", "课程测试.pdf", "？.txt"],
        )
        (folder / "实验.1").mkdir()
        rows = site_builder.build_site_index(self.root)["resources"]
        self.assertEqual({r["name"]: Path(r["path"]).name for r in rows}, {
            "总结.md": "总结.md", "课-程测试": "课程测试.pdf", "实验.1": "实验.1",
            "实验": "", "！": "",
        })

    def test_same_stem_requires_an_unambiguous_format_list(self) -> None:
        folder = self.make_review(["试卷|Markdown、Word"], ["试卷.docx", "试卷.md"])
        row = site_builder.build_site_index(self.root)["resources"][0]
        self.assertTrue(row["path"].endswith("/试卷.md"))
        candidates = site_builder.local_resource_candidates(folder)
        for types in ("Word", "Word、PDF", "Word、Word", ""):
            with self.subTest(types=types):
                self.assertEqual(len(site_builder.matching_resources("试卷", types, candidates)), 2)
        (folder / "试卷.doc").touch()
        with self.assertRaisesRegex(ValueError, "试卷.docx"):
            site_builder.build_site_index(self.root)

    def test_ambiguous_fallback_preserves_existing_index(self) -> None:
        self.make_review(["课程_总结|Word"], ["课程-总结.doc", "课程总结.ppt"])
        output = self.root / "resources.json"
        output.write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "课程_总结.*课程-总结.doc.*课程总结.ppt"):
            site_builder.write_site_index(self.root, output)
        self.assertEqual(output.read_bytes(), b"previous")

    def test_indexes_every_file_table_with_its_own_columns(self) -> None:
        folder = self.make_review(["复习题|Word"], ["复习题.doc", "回忆版.pdf", "真题.pdf"])
        with (folder / "README.md").open("a", encoding="utf-8") as stream:
            stream.write(
                "\n## 考研\n\n| 来源 | 文件名 | 备注 | 文件类型 |\n|---|---|---|---|\n"
                "| Issue | 回忆版 | 2024 年 | PDF |\n"
                "文件名|作者|文件大小|备注\n---|---|---|---\n真题|Alice|1 KB\n"
                "资源名|作者\n---|---\n在线资料|Bob\n"
            )
        index = site_builder.build_site_index(self.root)
        self.assertEqual(index["resource_count"], 3)
        self.assertEqual(index["courses"][0]["category_counts"]["复习资料"], 3)
        rows = {row["name"]: row for row in index["resources"]}
        self.assertEqual(rows["复习题"]["file_type"], "Word")
        self.assertEqual(rows["回忆版"]["source"], "Issue")
        self.assertEqual(rows["回忆版"]["remark"], "2024 年")
        self.assertTrue(rows["回忆版"]["path"].endswith("/回忆版.pdf"))
        self.assertEqual(rows["真题"]["author"], "Alice")
        self.assertEqual(rows["真题"]["remark"], "")

    def test_index_links_to_a_renamed_folder_and_file(self) -> None:
        folder = self.make_review(["复习提纲2014|PPT", "GET-2016年春|Folder"], ["复习提纲2014.ppt"])
        (folder / "GET-2016年春").mkdir()
        rows = site_builder.build_site_index(self.root)["resources"]
        self.assertEqual({Path(row["path"]).name for row in rows}, {"复习提纲2014.ppt", "GET-2016年春"})
        for row in rows:
            self.assertTrue(row["is_local"])
            self.assertEqual(row["url"], site_builder.github_url(row["path"]))

    def test_build_site_index_reads_readme_tables_and_matches_local_files(self) -> None:
        review_dir = self.course_root / "图论" / "复习资料"
        exam_dir = self.course_root / "图论" / "历年试题"
        review_dir.mkdir(parents=True)
        exam_dir.mkdir()
        (review_dir / "图论-复习重点.pdf").write_bytes(b"x")
        (exam_dir / "2025年春-期末考试-无答案.pdf").write_bytes(b"x")
        (review_dir / "README.md").write_text(
            "# 复习资料\n\n"
            "文件名|作者|来源|文件类型|文件大小|最近更新时间|备注\n"
            "---|---|---|---|---|---|---\n"
            "图论-复习重点|Alice|Local|PDF|1 KB|2025年1月1日|\n",
            encoding="utf-8",
        )
        (exam_dir / "README.md").write_text(
            "# 历年试题\n\n"
            "文件名|来源 | 文件类型|文件大小|备注\n"
            "---|--|------|-------|---\n"
            "2025年春-期末考试-无答案|GitHub Issue|PDF|1 KB|闭卷\n",
            encoding="utf-8",
        )

        index = site_builder.build_site_index(self.root)

        self.assertEqual(index["course_count"], 1)
        self.assertEqual(index["resource_count"], 2)
        course = index["courses"][0]
        self.assertEqual(course["name"], "图论")
        self.assertEqual(course["category_counts"]["复习资料"], 1)
        resources = {resource["name"]: resource for resource in index["resources"]}
        self.assertEqual(resources["图论-复习重点"]["path"], "课程目录/图论/复习资料/图论-复习重点.pdf")
        self.assertTrue(resources["2025年春-期末考试-无答案"]["is_local"])
        self.assertEqual(resources["2025年春-期末考试-无答案"]["remark"], "闭卷")

    def test_write_site_index_outputs_utf8_json(self) -> None:
        course_dir = self.course_root / "数据库原理及应用" / "作业"
        course_dir.mkdir(parents=True)
        (course_dir / "README.md").write_text(
            "# 作业\n\n文件名|文件类型|文件大小|备注\n---|---|---|---\n实验一|PDF|2 KB|\n",
            encoding="utf-8",
        )
        output = self.root / "site" / "data" / "resources.json"

        site_builder.write_site_index(self.root, output)

        data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(data["courses"][0]["name"], "数据库原理及应用")
        self.assertEqual(data["resources"][0]["name"], "实验一")


if __name__ == "__main__":
    unittest.main()

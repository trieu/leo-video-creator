"""Readable, lossless JSON <-> Markdown conversion for video job metadata."""
from __future__ import annotations

import argparse
import html
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jsonschema.validators import Draft202012Validator

SCHEMA_PATH = Path(__file__).with_name("job.schema.json")


class JsonMarkdownCodec:
    """Convert validated job metadata between JSON, Markdown, and HTML."""

    separator = "<!-- -->"
    list_marker = re.compile(r"\s*([-*+]|\d+[.)])\s")
    horizontal_rule = re.compile(r"\s*([-=*_])(\s*\1)*\s*")
    html_tag = r"<(?=[A-Za-z!/?])"
    plain_cell = re.compile(r"(?!.*__)[\w./](?:[\w .,:?!'@/()-]*[\w.?!/)])?")
    cell_words: dict[str, object] = {
        "—": None,
        "yes": True,
        "no": False,
        "true": True,
        "false": False,
        "null": None,
        "none": None,
    }

    def __init__(self, schema: Mapping[str, Any] | None = None):
        loaded_schema: dict[str, Any] = (
            dict(schema)
            if schema is not None
            else json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        )
        properties = loaded_schema.get("properties")
        if not isinstance(properties, dict):
            raise ValueError("Job schema must define an object of properties")
        self.schema = loaded_schema
        self.order = list(properties)
        markdown = loaded_schema.get("x-markdown", {})
        if not isinstance(markdown, dict):
            raise ValueError("Job schema x-markdown configuration must be an object")
        self.title_key = self._schema_property(markdown, "title_property", properties)
        self.call_to_action_key = self._schema_property(
            markdown,
            "call_to_action_property",
            properties,
        )
        self.keywords_key = self._schema_property(markdown, "keywords_property", properties)
        self.text_sections = self._section_properties(properties, "text")
        self.keywords_section = self._section_name(properties, self.keywords_key, "Keywords")
        settings_headings = markdown.get("settings_headings", ["Settings"])
        if not isinstance(settings_headings, list) or not all(
            isinstance(heading, str) for heading in settings_headings
        ):
            raise ValueError("x-markdown settings_headings must be a string array")
        self.settings_headings = list(settings_headings)
        self.sections = {
            self._normalize_label(self.keywords_section): self.keywords_key,
            **{self._normalize_label(heading): None for heading in self.settings_headings},
            **{
                self._normalize_label(heading): key
                for heading, key in self.text_sections.items()
            },
        }
        self.setting_keys = {
            self._normalize_label(key.replace("_", " ")): key
            for key in self.order
        }
        self.validator = Draft202012Validator(self.schema)

    @staticmethod
    def _schema_property(
        markdown: dict[str, Any],
        option: str,
        properties: dict[str, Any],
    ) -> str:
        key = markdown.get(option)
        if not isinstance(key, str) or key not in properties:
            raise ValueError(f"x-markdown {option} must reference a schema property")
        return key

    @staticmethod
    def _section_properties(
        properties: dict[str, Any],
        expected_format: str,
    ) -> dict[str, str]:
        sections = {}
        for key, definition in properties.items():
            if not isinstance(definition, dict):
                continue
            markdown = definition.get("x-markdown")
            if not isinstance(markdown, dict) or markdown.get("format") != expected_format:
                continue
            section = markdown.get("section")
            if not isinstance(section, str) or not section.strip():
                raise ValueError(f"{key} x-markdown section must be non-empty")
            sections[section] = key
        return sections

    @staticmethod
    def _section_name(
        properties: dict[str, Any],
        key: str,
        fallback: str,
    ) -> str:
        definition = properties[key]
        if not isinstance(definition, dict):
            return fallback
        markdown = definition.get("x-markdown")
        if isinstance(markdown, dict) and isinstance(markdown.get("section"), str):
            return markdown["section"]
        return fallback

    @staticmethod
    def _normalize_label(value: str) -> str:
        return re.sub(r"[\s_-]+", " ", value.strip().casefold())

    @staticmethod
    def _is_caps(line: str) -> bool:
        return (
            len(line) >= 4
            and line[0].isalnum()
            and line == line.strip()
            and line == line.upper()
            and sum(character.isalpha() for character in line) >= 3
        )

    @classmethod
    def _heading_level(cls, line: str) -> str:
        return "####" if re.match(r"\d+\. ", line) else "###"

    def _needs_escape(self, line: str) -> bool:
        body = line.lstrip("\\")
        marks, _, rest = body.partition(" ")
        return bool(
            self._section_for_line(body) is not None
            or self._normalize_label(body) in self.sections
            or self.horizontal_rule.fullmatch(body)
            or (marks in ("###", "####") and self._is_caps(rest))
        )

    @staticmethod
    def _fence_flags(lines: list[str]) -> list[bool]:
        """Mark code-fence lines and every line inside a code fence."""
        flags = []
        inside = False
        for line in lines:
            fence = line.lstrip().startswith(("```", "~~~"))
            flags.append(inside or fence)
            inside ^= fence
        return flags

    def encode_text(self, value: str) -> str:
        lines = value.split("\n")
        code = self._fence_flags(lines)
        output = []
        for index, line in enumerate(lines):
            if code[index]:
                output.append(line)
                continue

            heading = self._is_caps(line)
            if heading:
                encoded = f"{self._heading_level(line)} {line}"
            else:
                encoded = re.sub(self.html_tag, r"\\<", line)
                indent = len(encoded) - len(encoded.lstrip())
                if self._needs_escape(encoded[indent:]):
                    encoded = encoded[:indent] + "\\" + encoded[indent:]

            following = lines[index + 1] if index + 1 < len(lines) else ""
            joined = (
                not heading
                and bool(line.strip())
                and bool(following.strip())
                and not code[index + 1]
                and not self._is_caps(following)
                and not self.list_marker.match(following)
            )
            if joined and self.list_marker.match(line) and not following[0].isspace():
                output.extend((encoded, self.separator))
            else:
                output.append(encoded + ("\\" if joined else ""))
        return "\n".join(output)

    def decode_text(self, markdown: str) -> str:
        lines = [line for line in markdown.split("\n") if line != self.separator]
        output = []
        for line, code in zip(lines, self._fence_flags(lines)):
            if not code:
                line = line.removesuffix("\\")
                marks, _, rest = line.partition(" ")
                if self._is_caps(rest) and marks == self._heading_level(rest):
                    line = rest
                else:
                    indent = len(line) - len(line.lstrip())
                    body = line[indent:]
                    if body.startswith("\\") and self._needs_escape(body):
                        line = line[:indent] + body[1:]
                    line = re.sub(r"\\(" + self.html_tag + ")", r"\1", line)
            output.append(line)
        return "\n".join(output)

    @staticmethod
    def _inline_ok(value: object) -> bool:
        """Return whether a value is safe to show as Markdown without escaping."""
        return (
            isinstance(value, str)
            and value != ""
            and value == value.strip()
            and not re.search(r"[\n\r\\*`<&\[·]|__| #$|^([#>+=~-]|\d+[.)])", value)
        )

    def encode_cell(self, value: object) -> str:
        for word, meaning in self.cell_words.items():
            if value is meaning:
                return word
        if isinstance(value, str):
            if self.plain_cell.fullmatch(value) and value not in self.cell_words:
                return value
            if value and value == value.strip() and not re.search(r"[`\n\r]|^json:", value):
                return "`" + value.replace("|", "\\|") + "`"
        raw = json.dumps(value, ensure_ascii=False).replace("`", "\\u0060")
        return "`json:" + raw.replace("|", "\\|") + "`"

    def decode_cell(self, cell: str) -> object:
        normalized = cell.strip().casefold()
        if normalized in self.cell_words:
            return self.cell_words[normalized]
        if len(cell) > 1 and cell[0] == cell[-1] == "`":
            inner = cell[1:-1].replace("\\|", "|")
            return json.loads(inner[5:]) if inner.startswith("json:") else inner
        return cell

    def _section_for_line(self, line: str) -> str | None:
        match = re.fullmatch(r"#{1,2}\s+(.+?)\s*#*", line.strip())
        if not match:
            return None
        normalized = self._normalize_label(match[1])
        return normalized if normalized in self.sections else None

    @staticmethod
    def _table_cells(line: str) -> list[str]:
        stripped = line.strip()
        if stripped.startswith("|"):
            stripped = stripped[1:]
        if stripped.endswith("|"):
            stripped = stripped[:-1]
        return [
            cell.strip().replace("\\|", "|")
            for cell in re.split(r"(?<!\\)\|", stripped)
        ]

    @classmethod
    def _is_table_divider(cls, line: str) -> bool:
        cells = cls._table_cells(line)
        return bool(cells) and all(
            re.fullmatch(r":?-{3,}:?", cell)
            for cell in cells
        )

    def _parse_keywords(self, body: str) -> list[str]:
        if "·" in body:
            return [word.strip() for word in body.split("·") if word.strip()]
        keywords = []
        for line in body.splitlines():
            value = line.strip()
            if not value:
                continue
            value = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", value).strip()
            keywords.append(value)
        return keywords

    def validate(self, data: dict[str, Any]) -> None:
        errors = sorted(
            self.validator.iter_errors(data),
            key=lambda error: tuple(map(str, error.path)),
        )
        if errors:
            details = "\n".join(
                f"  {'.'.join(map(str, error.path)) or '(root)'}: {error.message}"
                for error in errors
            )
            raise ValueError(f"Invalid job:\n{details}")

    def _fences_closed(self, value: str) -> bool:
        """Check that an open code fence cannot swallow following sections."""
        return not self._fence_flags((value + "\nx").split("\n"))[-1]

    def to_markdown(self, data: Mapping[str, Any]) -> str:
        data = dict(data)
        self.validate(data)
        remaining = dict(data)
        parts = []

        if self._inline_ok(remaining.get(self.title_key)):
            parts.append(f"# {remaining.pop(self.title_key)}")
        if self._inline_ok(remaining.get(self.call_to_action_key)):
            parts.append(f"> {remaining.pop(self.call_to_action_key)}")

        keywords = remaining.get(self.keywords_key)
        if (
            isinstance(keywords, list)
            and keywords
            and all(isinstance(keyword, str) and self._inline_ok(keyword) for keyword in keywords)
        ):
            parts.append(f"## {self.keywords_section}\n\n" + " · ".join(keywords))
            remaining.pop(self.keywords_key)

        for heading, key in self.text_sections.items():
            value = remaining.get(key)
            if (
                isinstance(value, str)
                and value
                and "\r" not in value
                and value == value.strip("\n")
                and self._fences_closed(value)
                and self.decode_text(self.encode_text(value)) == value
            ):
                parts.append(f"## {heading}\n\n{self.encode_text(remaining.pop(key))}")

        rows = [
            f"| {key.replace('_', ' ').capitalize()} | {self.encode_cell(remaining[key])} |"
            for key in self.order
            if key in remaining
        ]
        if rows:
            parts.append(
                "\n".join(
                    [f"## {self.settings_headings[0]}", "", "| Setting | Value |", "|---|---|", *rows]
                )
            )
        return "\n\n".join(parts) + "\n"

    def from_markdown(self, markdown: str) -> dict[str, object]:
        lines = markdown.removeprefix("\ufeff").replace("\r\n", "\n").split("\n")
        chunks: dict[str, list[str]] = {"": []}
        current = ""
        for line, code in zip(lines, self._fence_flags(lines)):
            section = self._section_for_line(line) if not code else None
            if section is not None:
                if section in chunks:
                    raise ValueError(f"Repeated section {line!r}")
                current = section
                chunks[current] = []
            else:
                chunks[current].append(line)

        data: dict[str, object] = {}

        def put(key: str, value: object) -> None:
            if key in data:
                raise ValueError(f"{key!r} is given twice")
            data[key] = value

        for section, body_lines in chunks.items():
            body = "\n".join(body_lines).strip("\n")
            if section == "":
                for line in filter(str.strip, body_lines):
                    if line.startswith("# "):
                        put(self.title_key, line[2:].strip())
                    elif line.startswith("> "):
                        put(self.call_to_action_key, line[2:].strip())
                    else:
                        raise ValueError(f"Unexpected text before the first section: {line[:60]!r}")
            elif section in self.sections and self.sections[section] == self.keywords_key:
                put(self.keywords_key, self._parse_keywords(body))
            elif section in self.sections and self.sections[section] is not None:
                put(self.sections[section], self.decode_text(body))
            else:
                rows = [row.rstrip() for row in body_lines if row.strip()]
                if (
                    len(rows) < 2
                    or len(self._table_cells(rows[0])) != 2
                    or not self._is_table_divider(rows[1])
                ):
                    raise ValueError("Invalid settings table header")
                for row in rows[2:]:
                    cells = self._table_cells(row)
                    if len(cells) != 2:
                        raise ValueError(f"Bad settings row: {row[:60]!r}")
                    key = self.setting_keys.get(self._normalize_label(cells[0]))
                    if key is None:
                        raise ValueError(f"Unknown setting: {cells[0]!r}")
                    put(key, self.decode_cell(cells[1]))

        data = {
            key: data[key]
            for key in sorted(
                data,
                key=lambda key: self.order.index(key) if key in self.order else len(self.order),
            )
        }
        self.validate(data)
        return data

    def to_html(self, markdown: str) -> str:
        from markdown_it import MarkdownIt

        title = html.escape(str(self.from_markdown(markdown).get(self.title_key, "Video job")))
        body = MarkdownIt("commonmark").enable("table").render(markdown)
        return (
            '<!doctype html>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width">\n'
            f"<title>{title}</title>\n<style>{HTML_CSS}</style>\n{body}"
        )


class MetadataFileConverter:
    """Read metadata files and write the corresponding JSON, Markdown, or HTML."""

    default_names = {
        "json2md": "video-metadata.md",
        "md2json": "source-metadata.json",
        "md2html": "source-metadata.html",
    }

    def __init__(self, codec: JsonMarkdownCodec | None = None):
        self.codec = codec or JsonMarkdownCodec()

    @staticmethod
    def _read(path: Path) -> str:
        return path.read_text(encoding="utf-8-sig")

    @staticmethod
    def _write(path: Path, content: str) -> Path:
        path.write_text(content, encoding="utf-8", newline="\n")
        return path

    def convert(self, command: str, source: Path, target: Path | None = None) -> Path:
        if command not in self.default_names:
            raise ValueError(f"Unsupported metadata conversion: {command}")
        target = target or source.with_name(self.default_names[command])
        markdown = self._read(source)
        if command == "json2md":
            data = json.loads(markdown)
            if not isinstance(data, dict):
                raise ValueError("JSON metadata must be an object")
            result = self.codec.to_markdown(data)
        elif command == "md2json":
            result = json.dumps(self.codec.from_markdown(markdown), ensure_ascii=False, indent=2) + "\n"
        else:
            result = self.codec.to_html(markdown)
        return self._write(target, result)


HTML_CSS = """:root{color-scheme:light dark}body{font:17px/1.65 system-ui,sans-serif;max-width:46rem;margin:auto;padding:1.5rem}
h1{line-height:1.25}h2{margin-top:2.5rem;border-bottom:1px solid #8886}blockquote{margin:0;padding-left:1rem;border-left:4px solid #3b82f6}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #8886;padding:.4rem .7rem;text-align:left;overflow-wrap:anywhere}"""

DEFAULT_CODEC = JsonMarkdownCodec()


def validate(data: Mapping[str, Any]) -> None:
    DEFAULT_CODEC.validate(dict(data))


def encode_text(value: str) -> str:
    return DEFAULT_CODEC.encode_text(value)


def decode_text(markdown: str) -> str:
    return DEFAULT_CODEC.decode_text(markdown)


def encode_cell(value: object) -> str:
    return DEFAULT_CODEC.encode_cell(value)


def decode_cell(cell: str) -> object:
    return DEFAULT_CODEC.decode_cell(cell)


def to_markdown(data: Mapping[str, Any]) -> str:
    return DEFAULT_CODEC.to_markdown(data)


def from_markdown(markdown: str) -> dict[str, object]:
    return DEFAULT_CODEC.from_markdown(markdown)


def to_html(markdown: str) -> str:
    return DEFAULT_CODEC.to_html(markdown)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Convert job files between JSON, Markdown, and HTML.")
    parser.add_argument("command", choices=MetadataFileConverter.default_names)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path, nargs="?")
    args = parser.parse_args(argv)
    try:
        target = MetadataFileConverter().convert(args.command, args.source, args.target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(1, f"error: {exc}\n")
    print(target)


if __name__ == "__main__":
    main()

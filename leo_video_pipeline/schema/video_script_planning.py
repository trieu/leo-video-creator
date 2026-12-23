"""Turn a Markdown video script into job metadata and pipeline plans."""
from __future__ import annotations

import argparse
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..config import SUPPORTED_EXTENSIONS, normalize_language
from ..models import NarrationPlan, NarrationSegment, VisualPlan, VisualScene
from ..text import localize_spoken_numbers, validate_spoken_language
from ..visuals import natural_key
from .jsonmd import DEFAULT_CODEC, JsonMarkdownCodec


class ScriptError(ValueError):
    """An authoring error in a video script."""


class Scene(BaseModel):
    """One authored scene and its mapping to the pipeline models.

    Every field is a row in the scene's field table, except those listed in
    ``HEADING`` (read from the heading) and ``SECTIONS`` (read from ``####`` blocks).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    HEADING: ClassVar[tuple[str, ...]] = ("number", "title")
    SECTIONS: ClassVar[tuple[str, ...]] = ("visual_direction", "caption", "narration")

    number: int
    title: str = Field(min_length=1)
    narration: str = Field(min_length=1)
    visual_direction: str = ""
    caption: str = ""
    highlight: str = ""
    purpose: Literal["hook", "explain", "example", "contrast", "recap", "action"] = "explain"
    image: str | None = None
    duration: float | None = Field(default=None, gt=0)
    motion: Literal["zoom_in", "zoom_out", "pan_left", "pan_right", "static"] = "static"
    emphasis: tuple[str, ...] = Field(default=(), max_length=3)

    @field_validator("emphasis", mode="before")
    @classmethod
    def split_words(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(word.strip() for word in value.split("·") if word.strip())
        return value

    @classmethod
    def table_fields(cls) -> frozenset[str]:
        return frozenset(cls.model_fields) - set(cls.HEADING) - set(cls.SECTIONS)

    def to_narration_segment(self, image_index: int | None) -> NarrationSegment:
        return NarrationSegment(
            segment_id=self.number,
            section=self.title,
            purpose=self.purpose,
            key_idea=self.highlight or self.title,
            narration=self.narration,
            emphasis_words=list(self.emphasis),
            duration=self.duration,
            source_image_index=image_index,
        )

    def to_visual_scene(self, image_index: int | None) -> VisualScene:
        return VisualScene(
            segment_id=self.number,
            visual_type="text_card" if image_index is None else "image",
            image_index=image_index,
            title=self.title,
            caption=self.caption,
            highlight=self.highlight,
            motion=self.motion,
            visual_reason=self.visual_direction,
        )


class VideoScript(BaseModel):
    """A parsed script: validated job metadata plus ordered scenes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job: dict[str, object]
    scenes: tuple[Scene, ...] = Field(min_length=1)


@dataclass(frozen=True)
class _SceneBlock:
    """The raw lines of one scene and where they start, for error messages."""

    number: int
    title: str
    first_line: int
    lines: list[str]


class ScriptMarkdownParser:
    """Parse script Markdown. Override a method or pattern to change the syntax."""

    scenes_heading = re.compile(r"##\s+scenes\s*", re.IGNORECASE)
    scene_heading = re.compile(r"###\s+scene\s+(\d+)\s*[:.\-–—]\s*(.+?)\s*", re.IGNORECASE)
    comment = re.compile(r"<!--.*?-->", re.DOTALL)
    empty_values = ("", "—")
    scene_class: type[Scene] = Scene

    def __init__(self, codec: JsonMarkdownCodec = DEFAULT_CODEC):
        self.codec = codec

    def parse(self, markdown: str) -> VideoScript:
        lines = markdown.removeprefix("\ufeff").replace("\r\n", "\n").split("\n")
        cut = self._find_scenes_heading(lines)
        job = self._parse_job("\n".join(lines[:cut]))
        blocks = self._split_scenes(lines[cut + 1:], first_line=cut + 2)
        return VideoScript(job=job, scenes=tuple(self._parse_scene(block) for block in blocks))

    def _fenced(self, lines: list[str]) -> list[bool]:
        return self.codec._fence_flags(lines)

    def _find_scenes_heading(self, lines: list[str]) -> int:
        found = [
            i
            for i, (line, fenced) in enumerate(zip(lines, self._fenced(lines)))
            if not fenced and self.scenes_heading.fullmatch(line)
        ]
        if len(found) != 1:
            raise ScriptError(f"Expected exactly one '## Scenes' section, found {len(found)}")
        return found[0]

    def _parse_job(self, markdown: str) -> dict[str, object]:
        try:
            job = self.codec.from_markdown(markdown)
        except ValueError as error:
            raise ScriptError(str(error)) from error
        job.setdefault("summary_enabled", False)
        return job

    def _split_scenes(self, lines: list[str], first_line: int) -> list[_SceneBlock]:
        body = self.comment.sub(lambda match: "\n" * match[0].count("\n"), "\n".join(lines)).split("\n")
        starts: list[tuple[int, int, str]] = []
        for i, (line, fenced) in enumerate(zip(body, self._fenced(body))):
            if fenced or not re.match(r"#{1,3}\s", line):
                continue
            match = self.scene_heading.fullmatch(line)
            if not match:
                raise ScriptError(f"line {first_line + i}: expected '### Scene N: Title', got {line!r}")
            starts.append((i, int(match[1]), match[2]))
        if not starts:
            raise ScriptError("The script has no scenes")
        if any(line.strip() for line in body[:starts[0][0]]):
            raise ScriptError("Unexpected text between '## Scenes' and the first scene")
        if [number for _, number, _ in starts] != list(range(1, len(starts) + 1)):
            raise ScriptError("Scenes must be numbered 1, 2, 3...")
        ends = [start[0] for start in starts[1:]] + [len(body)]
        return [
            _SceneBlock(number, title, first_line + index + 1, body[index + 1:end])
            for (index, number, title), end in zip(starts, ends)
        ]

    def _parse_scene(self, block: _SceneBlock) -> Scene:
        fields: dict[str, object] = {}
        sections: dict[str, list[str]] = {}
        current: str | None = None
        for offset, (line, fenced) in enumerate(zip(block.lines, self._fenced(block.lines))):
            where = f"line {block.first_line + offset}"
            if not fenced and line.startswith("#### "):
                current = self._section_name(line, sections, where)
                sections[current] = []
            elif current:
                sections[current].append(line)
            elif line.strip():
                self._read_field(line, fields, where)

        values: dict[str, object] = {"number": block.number, "title": block.title}
        if block.number == 1:
            values["purpose"] = "hook"
        values.update({key: value for key, value in fields.items() if value not in self.empty_values})
        values.update({name: "\n".join(text).strip() for name, text in sections.items()})
        return self._build_scene(values)

    def _section_name(self, line: str, seen: dict[str, list[str]], where: str) -> str:
        name = "_".join(line[5:].casefold().split())
        if name not in self.scene_class.SECTIONS or name in seen:
            raise ScriptError(f"{where}: unknown or repeated subsection {line!r}")
        return name

    def _read_field(self, line: str, fields: dict[str, object], where: str) -> None:
        """Add one field-table row to ``fields``, ignoring the header and divider."""
        if not line.strip().startswith("|"):
            raise ScriptError(
                f"{where}: expected a field table or a '####' subsection, got {line[:50]!r}"
            )
        cells = self.codec._table_cells(line)
        if len(cells) == 2 and (
            self.codec._normalize_label(cells[0]) == "field"
            or self.codec._is_table_divider(line)
        ):
            return
        key = self.codec._normalize_label(cells[0] if cells else "").replace(" ", "_")
        if len(cells) != 2 or key not in self.scene_class.table_fields() or key in fields:
            raise ScriptError(f"{where}: bad, unknown or repeated field {line!r}")
        fields[key] = self.codec.decode_cell(cells[1])

    def _build_scene(self, values: dict[str, object]) -> Scene:
        try:
            return self.scene_class.model_validate(values)
        except ValidationError as error:
            details = "; ".join(
                f"{'.'.join(map(str, item['loc']))}: {item['msg']}"
                for item in error.errors()
            )
            raise ScriptError(f"Scene {values['number']}: {details}") from error


class VideoScriptPlanning:
    """Plan a video from an authored script."""

    parser_class: type[ScriptMarkdownParser] = ScriptMarkdownParser
    visual_style = "authored_script"

    def __init__(self, script: VideoScript, image_names: Sequence[str] = ()):
        """``image_names`` must be in the order the pipeline loads images."""
        self.script = script
        self.image_names = tuple(image_names)

    @classmethod
    def from_markdown(
        cls,
        markdown: str,
        image_names: Sequence[str] = (),
    ) -> VideoScriptPlanning:
        return cls(cls.parser_class().parse(markdown), image_names)

    @classmethod
    def from_file(cls, path: str | Path) -> VideoScriptPlanning:
        """Read a script and the images in its ``Input dir``."""
        path = Path(path)
        script = cls.parser_class().parse(path.read_text(encoding="utf-8-sig"))
        input_dir = path.parent / str(script.job["input_dir"])
        return cls(script, cls.list_images(input_dir))

    @staticmethod
    def list_images(directory: Path) -> list[str]:
        if not directory.is_dir():
            raise ScriptError(f"Input directory not found: {directory}")
        files = [
            path
            for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
        ]
        return [path.name for path in sorted(files, key=natural_key)]

    @property
    def job(self) -> dict[str, object]:
        return self.script.job

    @property
    def scenes(self) -> tuple[Scene, ...]:
        return self.script.scenes

    @property
    def language(self) -> str:
        return normalize_language(str(self.job.get("language", "vi")))

    def narration_plan(self) -> NarrationPlan:
        for scene in self.scenes:
            self._check_language(scene)
        return NarrationPlan(
            title=self.scenes[0].title,
            thesis=str(self.job["topic"]),
            language=self.language,
            segments=[
                scene.to_narration_segment(self._image_index(scene))
                for scene in self.scenes
            ],
            final_recap=self.scenes[-1].narration,
            closing_title=str(self.job["final_title"]),
            closing_call_to_action=str(self.job["call_to_action"]),
        )

    def visual_plan(self) -> VisualPlan:
        return VisualPlan(
            style=self.visual_style,
            scenes=[
                scene.to_visual_scene(self._image_index(scene))
                for scene in self.scenes
            ],
        )

    def documents(self) -> dict[str, dict]:
        """Return all outputs as JSON-ready objects, keyed by file name."""
        return {
            "source-metadata.json": self.job,
            "video-script.json": self.script.model_dump(mode="json"),
            "narration-plan.json": self.narration_plan().model_dump(mode="json"),
            "visual-plan.json": self.visual_plan().model_dump(mode="json"),
        }

    def export(self, out_dir: str | Path) -> list[Path]:
        documents = self.documents()
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        paths = []
        for name, data in documents.items():
            path = out / name
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            paths.append(path)
        return paths

    def _image_index(self, scene: Scene) -> int | None:
        if not scene.image:
            return None
        if scene.image not in self.image_names:
            raise ScriptError(
                f"Scene {scene.number}: image {scene.image!r} not found in input dir"
            )
        return self.image_names.index(scene.image)

    def _check_language(self, scene: Scene) -> None:
        spoken = localize_spoken_numbers(scene.narration, self.language)
        try:
            validate_spoken_language(spoken, self.language)
        except ValueError as error:
            raise ScriptError(f"Scene {scene.number}: {error}") from error


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Convert a Markdown video script into pipeline JSON."
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        paths = VideoScriptPlanning.from_file(args.source).export(
            args.out_dir or args.source.parent
        )
    except (OSError, ValueError) as error:
        parser.exit(1, f"error: {error}\n")
    for path in paths:
        print(path)

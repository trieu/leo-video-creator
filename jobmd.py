"""Compatibility exports for the original standalone metadata module."""

from leo_video_pipeline.schema.jsonmd import (
    JsonMarkdownCodec,
    MetadataFileConverter,
    decode_cell,
    decode_text,
    encode_cell,
    encode_text,
    from_markdown,
    main,
    to_html,
    to_markdown,
    validate,
)

__all__ = [
    "JsonMarkdownCodec",
    "MetadataFileConverter",
    "decode_cell",
    "decode_text",
    "encode_cell",
    "encode_text",
    "from_markdown",
    "main",
    "to_html",
    "to_markdown",
    "validate",
]


if __name__ == "__main__":
    main()

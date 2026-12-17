"""Classify an upload's media type into the evidence kinds the database allows."""

EVIDENCE_KINDS = ("text", "image", "audio", "video", "document", "other")

_DOCUMENT_TYPES = {
    "application/pdf",
    "application/msword",
    "application/rtf",
    "text/rtf",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/zip",
    "application/x-ole-storage",
    "text/csv",
    "text/markdown",
    "text/html",
}
_DOCUMENT_PREFIXES = (
    "application/vnd.openxmlformats-officedocument.",
    "application/vnd.oasis.opendocument.",
)


def kind_for_media_type(media_type: str) -> str:
    base = media_type.split(";", 1)[0].strip().lower()
    if base == "text/plain":
        return "text"
    if base in _DOCUMENT_TYPES or base.startswith(_DOCUMENT_PREFIXES):
        return "document"
    for kind in ("image", "audio", "video"):
        if base.startswith(kind + "/"):
            return kind
    if base.startswith("text/"):
        return "document"
    return "other"

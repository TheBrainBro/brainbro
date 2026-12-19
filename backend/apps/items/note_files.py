"""
Files pasted into notes as they were uploaded, for players and downloads.
Like an uploaded item's file: only known raster images show inline, the rest
is a download (players still play audio and video from it, in parts), so
nothing uploaded can run as a page on our origin.
"""

from django.http import Http404

from .ranges import file_response
from .uploads import INLINE_TYPES


def attachment_response(request, attachment):
    if not attachment.original:
        raise Http404
    mime = attachment.metadata.get("mime") or "application/octet-stream"
    response = file_response(
        request,
        attachment.original,
        content_type=mime,
        filename=attachment.metadata.get("filename") or attachment.original.name,
        as_attachment=mime not in INLINE_TYPES,
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response

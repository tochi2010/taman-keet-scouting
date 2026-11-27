"""Public web source recorded with a scouting clip."""

from urllib.parse import urlsplit


def source_url(report):
    source = report.get("source")
    if not isinstance(source, str):
        return None
    try:
        url = urlsplit(source)
        if url.scheme in {"https", "http"} and url.hostname and url.username is None:
            return source
    except ValueError:
        pass
    return None

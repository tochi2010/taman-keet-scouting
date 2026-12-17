"""Validated public capture URLs; no arbitrary protocols or embedded credentials."""
import re
from urllib.parse import urlsplit
from capture.youtube import video_url

def capture_url(raw):
    value=urlsplit(raw.strip())
    if value.scheme not in {'http','https'} or value.username or value.password or value.port:
        raise ValueError('Usa un enlace HTTPS publico de YouTube o Twitch')
    host=(value.hostname or '').lower()
    if host in {'twitch.tv','www.twitch.tv','m.twitch.tv'}:
        path=value.path.rstrip('/')
        if re.fullmatch(r'/videos/[0-9]+',path) or re.fullmatch(r'/[A-Za-z0-9_]{3,25}',path):
            if path.lower() in {'/directory','/downloads','/settings','/subscriptions'}:raise ValueError('Pega un canal o un VOD de Twitch')
            return 'https://www.twitch.tv'+path
        raise ValueError('Pega un canal de Twitch o https://www.twitch.tv/videos/ID')
    return video_url(raw)

def download_format(url):
    if urlsplit(url).hostname in {'www.twitch.tv','twitch.tv'}:
        return 'best[height<=720]/best'
    return 'b[ext=mp4][height<=720]/bv[ext=mp4][height<=720]+ba[ext=m4a]'

# -*- coding: utf-8 -*-
"""
What Kodi showed the user of the resume points, and which playstates the user
changed in Kodi lately.

Kodi announces any change of an item without a play count the same way
(VideoLibrary.OnUpdate): a "Reset resume position", but also changed details,
a user rating or new art. A reset is only one if Kodi had that resume point:
the Plex ids Kodi had a resume point of when PKC last looked
(library_sync.resume_sync.remember_kodi_resume_points) or when PKC wrote one
after its own playback. A resume point another client set on the PMS since is
none Kodi knew of.

The resume sync must not write a playstate from before a change in Kodi back
into Kodi: it leaves out the Plex ids the user changed in Kodi since it began.
"""
from threading import Lock
from time import monotonic

LOCK = Lock()
# Plex ids Kodi has a resume point of
KNOWN = set()
# Plex id: monotonic() of the last change in Kodi sent to the PMS
CHANGED = {}
# Plex ids whose change in Kodi is on its way to the PMS
PENDING = set()


def remember(plex_ids):
    """Kodi has a resume point of exactly PLEX_IDS"""
    with LOCK:
        KNOWN.clear()
        KNOWN.update(plex_ids)


def note(plex_id):
    """Kodi has a resume point of PLEX_ID now"""
    with LOCK:
        KNOWN.add(plex_id)


def forget(plex_id):
    """Kodi has no resume point of PLEX_ID it showed the user (playing it)"""
    with LOCK:
        KNOWN.discard(plex_id)


def knew(plex_id):
    with LOCK:
        return plex_id in KNOWN


def change_begins(plex_id):
    with LOCK:
        PENDING.add(plex_id)
        CHANGED[plex_id] = monotonic()


def change_ends(plex_id):
    with LOCK:
        PENDING.discard(plex_id)
        CHANGED[plex_id] = monotonic()


def now():
    return monotonic()


def changed_since(begin):
    """
    The Plex ids changed in Kodi since BEGIN (now()) or still on their way to
    the PMS. Forgets the older changes.
    """
    with LOCK:
        for plex_id in [k for k, t in CHANGED.items()
                        if t < begin and k not in PENDING]:
            del CHANGED[plex_id]
        return set(CHANGED) | PENDING

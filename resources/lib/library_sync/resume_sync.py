# -*- coding: utf-8 -*-
"""
Brings Kodi's resume points and watched states of the movies and episodes in
line with the PMS, between the full syncs.

The PMS tells nobody over its websocket when another client changes a resume
point or a watched state (scrobble, unscrobble, a stopped playback): the full
sync's playstate pass picks such a change up, by default only once an hour.
This asks the PMS, per synced library section, for
- the items in progress (the watched ones too),
- the items viewed last: what another client watched, marked as watched or
  started lately,
- the number of watched items,
and writes the playstate of these, of the items Kodi still has a resume point
of, and, if the number of watched items differs from Kodi's, of the ones Kodi
has as watched but the PMS not any more.
"""
from logging import getLogger

from .. import plex_functions as PF, itemtypes, timing, app, variables as v
from ..kodi_db import KodiVideoDB
from ..plex_db import PlexDB
from .common import update_kodi_library

LOG = getLogger('PLEX.sync.resume_sync')

# Seconds between two syncs of the playstates; one runs right away on a
# screensaver that went off and after Kodi woke up (app.SYNC.run_resume_sync)
INTERVAL = 120
# Items viewed last per section, by lastViewedAt
RECENT = 50

# Plex type of the section: Plex type of its items with a resume point
KINDS = ((v.PLEX_TYPE_MOVIE, v.PLEX_TYPE_MOVIE),
         (v.PLEX_TYPE_SHOW, v.PLEX_TYPE_EPISODE))

# Plex type: (watched on the PMS, watched in Kodi) when the search for items
# unwatched on the PMS last ran; it does not run again until that changes
LAST_SEARCH = {}


def _kodi_plex_ids(plex_type, sql):
    """
    The Plex ids of the synced items of PLEX_TYPE whose Kodi files SQL selects
    """
    with KodiVideoDB(lock=False) as kodidb:
        kodidb.cursor.execute(sql)
        file_ids = {row[0] for row in kodidb.cursor.fetchall()}
    if not file_ids:
        return set()
    columns = 'kodi_fileid, kodi_fileid_2' \
        if plex_type == v.PLEX_TYPE_EPISODE else 'kodi_fileid'
    with PlexDB(lock=False) as plexdb:
        plexdb.cursor.execute('SELECT plex_id, %s FROM %s'
                              % (columns, plex_type))
        return {row[0] for row in plexdb.cursor.fetchall()
                if file_ids.intersection(row[1:])}


def plex_ids_with_resume(plex_type):
    """
    The Plex ids of the synced items of PLEX_TYPE Kodi has a resume point of
    """
    return _kodi_plex_ids(plex_type,
                          'SELECT idFile FROM bookmark WHERE type = 1')


def plex_ids_watched(plex_type):
    """
    The Plex ids of the synced items of PLEX_TYPE Kodi has as watched
    """
    return _kodi_plex_ids(plex_type,
                          'SELECT idFile FROM files WHERE playCount > 0')


def _write(plex_type, items):
    """
    Writes the playstates of the XML elements ITEMS; True if Kodi's DB changed
    """
    if not items:
        return False
    itemtype = itemtypes.ITEMTYPE_FROM_PLEXTYPE[plex_type]
    with itemtype(timing.unix_timestamp()) as context:
        before = context.kodiconn.total_changes
        for xml in items:
            context.update_userdata(xml, plex_type)
        return context.kodiconn.total_changes != before


def _sync_kind(section_type, plex_type):
    """
    Returns None if the PMS did not answer, else whether Kodi's DB changed
    """
    sections = [s for s in app.SYNC.sections
                if s.sync_to_kodi and s.section_type == section_type]
    if not sections:
        return False
    items = {}
    watched_on_pms = 0
    for section in sections:
        in_progress = PF.in_progress(section.section_id, plex_type)
        recent = PF.recently_viewed(section.section_id, plex_type, RECENT)
        count = PF.watched(section.section_id, plex_type, count_only=True)
        if in_progress is None or recent is None or count is None:
            return None
        for xml in list(in_progress) + list(recent):
            items[int(xml.get('ratingKey'))] = xml
        watched_on_pms += count
    # Items Kodi still shows in progress, the PMS does not any more
    gone = plex_ids_with_resume(plex_type) - set(items)
    if gone:
        xml = PF.playstates(sorted(gone))
        if xml is None:
            return None
        items.update((int(x.get('ratingKey')), x) for x in xml)
    changed = _write(plex_type, items.values())
    # Items Kodi has as watched, the PMS not any more
    watched_in_kodi = plex_ids_watched(plex_type)
    counts = (watched_on_pms, len(watched_in_kodi))
    if watched_on_pms == len(watched_in_kodi):
        LAST_SEARCH.pop(plex_type, None)
        return changed
    if LAST_SEARCH.get(plex_type) == counts:
        # E.g. items the PMS has that are not synced yet
        return changed
    LAST_SEARCH[plex_type] = counts
    LOG.info('%s %ss watched on the PMS, %s in Kodi: looking for the ones '
             'that are not any more', watched_on_pms, plex_type,
             len(watched_in_kodi))
    on_pms = set()
    for section in sections:
        plex_ids = PF.watched(section.section_id, plex_type)
        if plex_ids is None:
            return None
        on_pms |= plex_ids
    unwatched = watched_in_kodi - on_pms
    if not unwatched:
        return changed
    xml = PF.playstates(sorted(unwatched))
    if xml is None:
        return None
    return _write(plex_type, xml) or changed


def sync_resume_points():
    """
    Returns True if Kodi has the PMS' playstates now, False if the PMS did not
    answer
    """
    answered, changed = True, False
    for section_type, plex_type in KINDS:
        result = _sync_kind(section_type, plex_type)
        if result is None:
            answered = False
        else:
            changed = changed or result
    if changed:
        LOG.info('Updated resume points or watched states from the PMS')
        update_kodi_library(video=True, music=False)
    return answered

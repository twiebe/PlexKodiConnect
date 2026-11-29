# -*- coding: utf-8 -*-
"""
Brings Kodi's resume points and watched states of the movies and episodes in
progress in line with the PMS, between the full syncs.

The PMS tells nobody over its websocket when another client changes a resume
point or a watched state (scrobble, unscrobble, a stopped playback): the full
sync's playstate pass picks such a change up, by default only once an hour.
This asks the PMS for the items in progress of every synced library section
(one small request each) and, for the ones Kodi still has a resume point of,
for their playstate, and writes what differs.
"""
from logging import getLogger

from .. import plex_functions as PF, itemtypes, timing, app, variables as v
from ..kodi_db import KodiVideoDB
from ..plex_db import PlexDB
from .common import update_kodi_library

LOG = getLogger('PLEX.sync.resume_sync')

# Seconds between two syncs of the resume points; one runs right away on a
# screensaver that went off and after Kodi woke up (app.SYNC.run_resume_sync)
INTERVAL = 120

# Plex type of the section: Plex type of its items with a resume point
KINDS = ((v.PLEX_TYPE_MOVIE, v.PLEX_TYPE_MOVIE),
         (v.PLEX_TYPE_SHOW, v.PLEX_TYPE_EPISODE))


def plex_ids_with_resume(plex_type):
    """
    The Plex ids of the synced items of PLEX_TYPE Kodi has a resume point of
    """
    with KodiVideoDB(lock=False) as kodidb:
        kodidb.cursor.execute('SELECT idFile FROM bookmark WHERE type = 1')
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


def sync_resume_points():
    """
    Returns True if Kodi has the PMS' playstates of the items in progress
    now, False if the PMS did not answer
    """
    changed = False
    for section_type, plex_type in KINDS:
        sections = [s for s in app.SYNC.sections
                    if s.sync_to_kodi and s.section_type == section_type]
        if not sections:
            continue
        items = {}
        for section in sections:
            xml = PF.in_progress(section.section_id, plex_type)
            if xml is None:
                return False
            items.update((int(x.get('ratingKey')), x) for x in xml)
        # Items Kodi still shows in progress, the PMS does not any more
        gone = plex_ids_with_resume(plex_type) - set(items)
        if gone:
            xml = PF.playstates(sorted(gone))
            if xml is None:
                return False
            items.update((int(x.get('ratingKey')), x) for x in xml)
        if not items:
            continue
        itemtype = itemtypes.ITEMTYPE_FROM_PLEXTYPE[plex_type]
        with itemtype(timing.unix_timestamp()) as context:
            before = context.kodiconn.total_changes
            for xml in items.values():
                context.update_userdata(xml, plex_type)
            if context.kodiconn.total_changes != before:
                changed = True
    if changed:
        LOG.info('Updated resume points or watched states from the PMS')
        update_kodi_library(video=True, music=False)
    return True

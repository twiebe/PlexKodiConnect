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

A section that does not answer (deleted, or a Plex Home user switch) is left
out of this run. The playstates the user changed in Kodi since the run began
are not written: the PMS may not have them yet.
"""
from logging import getLogger

from .. import plex_functions as PF, itemtypes, timing, app, variables as v
from .. import kodi_resume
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

# Plex type: (watched on the PMS - watched in Kodi, unix time) of the last
# search for the items unwatched on the PMS. It runs again when the difference
# changes, a difference that stays (e.g. items not synced yet) is searched
# once per full sync interval
LAST_SEARCH = {}
# Seconds between two searches for the same difference if the full sync
# interval is not known
SEARCH_INTERVAL = 3600


def _kodi_plex_ids(plex_type, sql, section_ids=None):
    """
    The Plex ids of the synced items of PLEX_TYPE whose Kodi files SQL
    selects, only of the sections SECTION_IDS if given
    """
    with KodiVideoDB(lock=False) as kodidb:
        kodidb.cursor.execute(sql)
        file_ids = {row[0] for row in kodidb.cursor.fetchall()}
    if not file_ids:
        return set()
    columns = 'kodi_fileid, kodi_fileid_2' \
        if plex_type == v.PLEX_TYPE_EPISODE else 'kodi_fileid'
    with PlexDB(lock=False) as plexdb:
        plexdb.cursor.execute('SELECT plex_id, section_id, %s FROM %s'
                              % (columns, plex_type))
        return {row[0] for row in plexdb.cursor.fetchall()
                if file_ids.intersection(row[2:]) and
                (section_ids is None or row[1] in section_ids)}


def plex_ids_with_resume(plex_type, section_ids=None):
    """
    The Plex ids of the synced items of PLEX_TYPE Kodi has a resume point of
    """
    return _kodi_plex_ids(plex_type,
                          'SELECT idFile FROM bookmark WHERE type = 1',
                          section_ids)


def plex_ids_watched(plex_type, section_ids=None):
    """
    The Plex ids of the synced items of PLEX_TYPE Kodi has as watched
    """
    return _kodi_plex_ids(plex_type,
                          'SELECT idFile FROM files WHERE playCount > 0',
                          section_ids)


def remember_kodi_resume_points():
    """
    Tells kodi_resume the resume points Kodi has, the ones a "Reset resume
    position" can remove. Call it after anything wrote resume points to Kodi
    """
    plex_ids = set()
    for _, plex_type in KINDS:
        plex_ids |= plex_ids_with_resume(plex_type)
    kodi_resume.remember(plex_ids)


def _write(plex_type, items, begin):
    """
    Writes the playstates of the XML elements ITEMS but of the ones the user
    changed in Kodi since BEGIN; True if Kodi's DB changed
    """
    changed_in_kodi = kodi_resume.changed_since(begin)
    items = [x for x in items
             if int(x.get('ratingKey')) not in changed_in_kodi]
    if not items:
        return False
    itemtype = itemtypes.ITEMTYPE_FROM_PLEXTYPE[plex_type]
    with itemtype(timing.unix_timestamp()) as context:
        before = context.kodiconn.total_changes
        for xml in items:
            context.update_userdata(xml, plex_type)
        return context.kodiconn.total_changes != before


def _search_interval():
    return app.SYNC.full_sync_intervall or SEARCH_INTERVAL


def _sync_kind(section_type, plex_type, begin):
    """
    Returns None if the PMS did not answer for any section, else whether
    Kodi's DB changed
    """
    sections = [s for s in app.SYNC.sections
                if s.sync_to_kodi and s.section_type == section_type]
    if not sections:
        return False
    items = {}
    watched_on_pms = 0
    answered = []
    for section in sections:
        in_progress = PF.in_progress(section.section_id, plex_type)
        recent = PF.recently_viewed(section.section_id, plex_type, RECENT)
        count = PF.watched(section.section_id, plex_type, count_only=True)
        if in_progress is None or recent is None or count is None:
            LOG.warn('No playstates of section %s from the PMS, leaving it '
                     'out', section.section_id)
            continue
        answered.append(section.section_id)
        for xml in list(in_progress) + list(recent):
            items[int(xml.get('ratingKey'))] = xml
        watched_on_pms += count
    if not answered:
        return None
    # Items Kodi still shows in progress, the PMS does not any more
    gone = plex_ids_with_resume(plex_type, answered) - set(items)
    if gone:
        xml = PF.playstates(sorted(gone))
        if xml is not None:
            items.update((int(x.get('ratingKey')), x) for x in xml)
    changed = _write(plex_type, items.values(), begin)
    if len(answered) < len(sections):
        # The counts of the sections that answered say nothing
        return changed
    # Items Kodi has as watched, the PMS not any more. Kodi's count is the
    # one after the items viewed last are written: an equal count leaves a
    # difference to the full sync
    watched_in_kodi = plex_ids_watched(plex_type)
    difference = watched_on_pms - len(watched_in_kodi)
    if not difference:
        LAST_SEARCH.pop(plex_type, None)
        return changed
    last = LAST_SEARCH.get(plex_type)
    now = timing.unix_timestamp()
    if (last and last[0] == difference and
            now - last[1] < _search_interval()):
        # E.g. items the PMS has that are not synced yet
        return changed
    LAST_SEARCH[plex_type] = (difference, now)
    LOG.info('%s %ss watched on the PMS, %s in Kodi: looking for the ones '
             'that are not any more', watched_on_pms, plex_type,
             len(watched_in_kodi))
    on_pms = set()
    for section in sections:
        plex_ids = PF.watched(section.section_id, plex_type)
        if plex_ids is None:
            return changed
        on_pms |= plex_ids
    unwatched = watched_in_kodi - on_pms
    if not unwatched:
        return changed
    xml = PF.playstates(sorted(unwatched))
    if xml is None:
        return changed
    return _write(plex_type, xml, begin) or changed


class Schedule(object):
    """When the resume sync runs: every INTERVAL seconds and when asked for
    (app.SYNC.run_resume_sync), not during a playback nor right at its stop,
    racing the stop's report to the PMS"""

    def __init__(self, now):
        self.last = now

    def due(self, now, playing):
        if playing:
            self.last = now
            app.SYNC.run_resume_sync = False
            return False
        if app.SYNC.run_resume_sync or now - self.last > INTERVAL:
            app.SYNC.run_resume_sync = False
            self.last = now
            return True
        return False


def sync_resume_points():
    """
    Returns True if Kodi has the PMS' playstates now, False if the PMS did not
    answer
    """
    begin = kodi_resume.now()
    answered, changed = True, False
    for section_type, plex_type in KINDS:
        result = _sync_kind(section_type, plex_type, begin)
        if result is None:
            answered = False
        else:
            changed = changed or result
    remember_kodi_resume_points()
    if changed:
        LOG.info('Updated resume points or watched states from the PMS')
        update_kodi_library(video=True, music=False)
    return answered

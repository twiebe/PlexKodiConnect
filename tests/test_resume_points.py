"""
Resume points both ways: Kodi's "Reset resume position" to the PMS
(kodimonitor), and the PMS' resume points to Kodi between the full syncs
(library_sync.resume_sync).
"""
import sqlite3

import pytest

from resources.lib import kodimonitor, kodi_resume, backgroundthread, \
    plex_functions as PF
from resources.lib.library_sync import resume_sync
from tests import plex
from tests.test_sync_hangs import run_sync

# Plex' viewOffset is in milliseconds
OFFSET = 300000


@pytest.fixture
def pms(pkc, dbs, monkeypatch):
    """Movies 1 to 5 synced to Kodi: 1 watched, 2 started, 3 watched and
    started; the PMS answers the requests of the resume sync from its items"""
    fake = plex.FakePMS([plex.movie(1, view_count=1),
                         plex.movie(2, view_offset=OFFSET),
                         plex.movie(3, view_count=1, view_offset=OFFSET),
                         plex.movie(4),
                         plex.movie(5)]).install(monkeypatch)
    assert run_sync(fake, plex.movie_section()).successful
    fake.in_progress_fails = False
    fake.playstate_requests = []

    def in_progress(section_id, plex_type):
        if fake.in_progress_fails:
            return None
        return plex.container(*[m for m in fake.movies.values()
                                if m.get('viewOffset')])

    def playstates(plex_ids):
        fake.playstate_requests.append(list(plex_ids))
        return [fake.movies[x] for x in plex_ids if x in fake.movies]

    def recently_viewed(section_id, plex_type, number):
        viewed = [m for m in fake.movies.values() if m.get('lastViewedAt')]
        viewed.sort(key=lambda m: -int(m.get('lastViewedAt')))
        return plex.container(*viewed[:number])

    fake.watched_requests = []

    def watched(section_id, plex_type, count_only=False):
        fake.watched_requests.append(count_only)
        plex_ids = {k for k, m in fake.movies.items() if m.get('viewCount')}
        return len(plex_ids) if count_only else plex_ids

    monkeypatch.setattr(PF, 'in_progress', in_progress)
    monkeypatch.setattr(PF, 'recently_viewed', recently_viewed)
    monkeypatch.setattr(PF, 'watched', watched)
    monkeypatch.setattr(PF, 'playstates', playstates)
    monkeypatch.setattr(resume_sync, 'LAST_SEARCH', {})
    pkc.SYNC.sections = [plex.plex_section()]
    fake.scrobbles = []
    monkeypatch.setattr(PF, 'scrobble',
                        lambda plex_id, state: fake.scrobbles.append((plex_id, state)))
    fake.refreshes = []
    monkeypatch.setattr(resume_sync, 'update_kodi_library',
                        lambda **kwargs: fake.refreshes.append(kwargs))
    # The resets run right away, not in the background
    fake.tasks = []

    def add_task(task):
        fake.tasks.append(task)
        task.run()

    monkeypatch.setattr(backgroundthread.BGThreader, 'addTask', add_task)
    monkeypatch.setattr(kodimonitor, 'RESET_WAIT', 0)
    monkeypatch.setattr(kodi_resume, 'KNOWN', set())
    monkeypatch.setattr(kodi_resume, 'CHANGED', {})
    monkeypatch.setattr(kodi_resume, 'PENDING', set())
    # As after the full sync
    resume_sync.remember_kodi_resume_points()
    return fake


def kodi_state(dbs):
    """{title: (play count, resume seconds)} of Kodi's movies"""
    con = sqlite3.connect(dbs['DB_VIDEO_PATH'])
    rows = con.execute('''
        SELECT movie.c00, files.playCount, bookmark.timeInSeconds
        FROM movie JOIN files ON files.idFile = movie.idFile
        LEFT JOIN bookmark ON bookmark.idFile = movie.idFile AND bookmark.type = 1
    ''').fetchall()
    con.close()
    return {title: (playcount or 0, resume or 0) for title, playcount, resume in rows}


def kodi_id(dbs, plex_id):
    con = sqlite3.connect(dbs['DB_PLEX_PATH'])
    row = con.execute('SELECT kodi_id FROM movie WHERE plex_id = ?',
                      (plex_id, )).fetchone()
    con.close()
    return row[0]


def remove_bookmark(dbs, plex_id):
    """Kodi's "Reset resume position" """
    con = sqlite3.connect(dbs['DB_VIDEO_PATH'])
    con.execute('DELETE FROM bookmark WHERE idFile = '
                '(SELECT idFile FROM movie WHERE idMovie = ?)',
                (kodi_id(dbs, plex_id), ))
    con.commit()
    con.close()


def set_on_pms(pms, plex_id, **attrib):
    """Another client changed the playstate of PLEX_ID on the PMS"""
    item = pms.movies[plex_id]
    for key, value in attrib.items():
        if value is None:
            item.attrib.pop(key, None)
        else:
            item.set(key, str(value))


def test_the_synced_state(pms, dbs):
    assert kodi_state(dbs) == {'Movie 1': (1, 0), 'Movie 2': (0, 300),
                               'Movie 3': (1, 300), 'Movie 4': (0, 0),
                               'Movie 5': (0, 0)}


# Kodi to the PMS

def test_a_reset_of_a_watched_item_keeps_it_watched(pms, dbs):
    remove_bookmark(dbs, 3)
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 3), 'type': 'movie'})
    # Only unscrobble removes the resume point on the PMS
    assert pms.scrobbles == [(3, 'unwatched'), (3, 'watched')]


def test_a_reset_of_a_started_item(pms, dbs):
    remove_bookmark(dbs, 2)
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 2), 'type': 'movie'})
    assert pms.scrobbles == [(2, 'unwatched')]


def test_nothing_is_sent_while_kodi_still_has_a_resume_point(pms, dbs):
    # E.g. changed details of a started movie
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 3), 'type': 'movie'})
    assert pms.scrobbles == []
    assert 3 not in pms.metadata_requests[-1:]


def test_nothing_is_sent_if_the_pms_has_no_resume_point(pms, dbs):
    # Changed details of a watched movie: it used to be scrobbled again,
    # one view more each time
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 1), 'type': 'movie'})
    assert pms.scrobbles == []


def test_the_item_form_without_a_play_count_is_a_reset_too(pms, dbs):
    remove_bookmark(dbs, 2)
    kodimonitor._videolibrary_onupdate(
        {'item': {'id': kodi_id(dbs, 2), 'type': 'movie'}})
    assert pms.scrobbles == [(2, 'unwatched')]


def test_a_play_count_still_sets_the_watched_state(pms, dbs):
    kodimonitor._videolibrary_onupdate(
        {'item': {'id': kodi_id(dbs, 4), 'type': 'movie'}, 'playcount': 1})
    kodimonitor._videolibrary_onupdate(
        {'item': {'id': kodi_id(dbs, 1), 'type': 'movie'}, 'playcount': 0})
    assert pms.scrobbles == [(4, 'watched'), (1, 'unwatched')]


@pytest.mark.parametrize('kodi_type', ('tvshow', 'season'))
def test_a_show_or_season_is_marked_by_its_episodes(pms, kodi_type, monkeypatch):
    # Kodi announces each episode too: a scrobble of the show as well counted
    # every episode twice
    monkeypatch.setattr(kodimonitor.PlexDB, 'item_by_kodi_id',
                        lambda self, kodi_id, kodi_type: {'plex_id': 3})
    kodimonitor._videolibrary_onupdate(
        {'item': {'id': 1, 'type': kodi_type}, 'playcount': 1})
    assert pms.scrobbles == []


def test_an_item_pkc_did_not_sync_is_left_alone(pms, dbs):
    kodimonitor._videolibrary_onupdate({'id': 999, 'type': 'movie'})
    assert pms.scrobbles == []


def test_the_reset_runs_off_the_monitor(pms, dbs):
    remove_bookmark(dbs, 2)
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 2), 'type': 'movie'})
    assert len(pms.tasks) == 1
    assert pms.scrobbles == [(2, 'unwatched')]


def test_changed_details_of_an_item_kodi_had_no_resume_point_of(pms, dbs):
    # Another client started movie 4 since the last sync, then Kodi announces
    # e.g. a new user rating: Kodi never had that resume point
    set_on_pms(pms, 4, viewOffset=OFFSET, viewCount=1)
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 4), 'type': 'movie'})
    assert pms.scrobbles == []
    assert pms.tasks == []


def test_the_item_kodi_plays_is_no_reset(pms, dbs):
    # A playlist moves on: Kodi updates the item it played before, PKC
    # already plays the next one
    kodi_resume.forget(2)
    remove_bookmark(dbs, 2)
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 2), 'type': 'movie'})
    assert pms.scrobbles == []


def test_a_resume_point_of_our_own_playback_can_be_reset(pms, dbs):
    kodi_resume.forget(4)
    set_on_pms(pms, 4, viewOffset=OFFSET)
    kodi_resume.note(4)
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 4), 'type': 'movie'})
    assert pms.scrobbles == [(4, 'unwatched')]


def test_a_failing_reset_is_logged(pms, dbs, monkeypatch):
    def fail(plex_id, state):
        raise ValueError('broken')

    monkeypatch.setattr(PF, 'scrobble', fail)
    remove_bookmark(dbs, 2)
    kodimonitor._videolibrary_onupdate({'id': kodi_id(dbs, 2), 'type': 'movie'})
    assert kodi_resume.PENDING == set()


def test_a_reset_during_a_sync_run_is_not_overwritten(pms, dbs, monkeypatch):
    # The PMS answers with the resume point before it got the reset
    in_progress = PF.in_progress

    def reset_meanwhile(section_id, plex_type):
        xml = in_progress(section_id, plex_type)
        remove_bookmark(dbs, 2)
        kodi_resume.change_begins(2)
        return xml

    monkeypatch.setattr(PF, 'in_progress', reset_meanwhile)
    resume_sync.sync_resume_points()
    assert kodi_state(dbs)['Movie 2'] == (0, 0)


# The PMS to Kodi

def test_a_resume_point_removed_on_the_pms(pms, dbs):
    set_on_pms(pms, 2, viewOffset=None)
    set_on_pms(pms, 3, viewOffset=None)
    assert resume_sync.sync_resume_points()
    assert kodi_state(dbs)['Movie 2'] == (0, 0)
    assert kodi_state(dbs)['Movie 3'] == (1, 0)
    # Asked for the one Kodi still had and the PMS did not list, not for
    # every item (3 is one of the items viewed last)
    assert pms.playstate_requests == [[2]]
    assert pms.refreshes == [{'video': True, 'music': False}]


def test_a_resume_point_set_on_the_pms(pms, dbs):
    set_on_pms(pms, 4, viewOffset=120000)
    set_on_pms(pms, 2, viewOffset=600000)
    assert resume_sync.sync_resume_points()
    state = kodi_state(dbs)
    assert state['Movie 4'] == (0, 120)
    assert state['Movie 2'] == (0, 600)
    assert pms.playstate_requests == []


def test_unscrobbled_on_the_pms(pms, dbs):
    set_on_pms(pms, 3, viewOffset=None, viewCount=None, lastViewedAt=None)
    assert resume_sync.sync_resume_points()
    assert kodi_state(dbs)['Movie 3'] == (0, 0)


def test_marked_as_watched_on_another_client(pms, dbs):
    set_on_pms(pms, 4, viewCount=1, lastViewedAt=plex.UPDATED_AT + 50)
    assert resume_sync.sync_resume_points()
    assert kodi_state(dbs)['Movie 4'] == (1, 0)
    # The number of watched items is the same now: no search
    assert pms.watched_requests == [True]


def test_marked_as_unwatched_on_another_client(pms, dbs):
    set_on_pms(pms, 1, viewCount=None, lastViewedAt=None)
    assert resume_sync.sync_resume_points()
    assert kodi_state(dbs)['Movie 1'] == (0, 0)
    assert pms.watched_requests == [True, False]
    assert pms.playstate_requests == [[1]]


def test_a_difference_that_stays_is_searched_once(pms, dbs, monkeypatch):
    # E.g. a watched item the PMS has that is not synced yet
    set_on_pms(pms, 1, viewCount=None, lastViewedAt=None)
    monkeypatch.setattr(resume_sync, '_write', lambda *args: False)
    assert resume_sync.sync_resume_points()
    assert resume_sync.sync_resume_points()
    assert pms.watched_requests == [True, False, True]


def test_a_difference_that_stays_is_not_searched_on_changes_elsewhere(pms, dbs, monkeypatch):
    # Movie 5 watched on the PMS, not synced: the difference stays when
    # another client watches movie 4
    monkeypatch.setattr(resume_sync, 'plex_ids_watched',
                        lambda plex_type, section_ids=None: {1, 3})
    set_on_pms(pms, 5, viewCount=1)
    resume_sync.sync_resume_points()
    set_on_pms(pms, 4, viewCount=1, lastViewedAt=plex.UPDATED_AT + 50)
    monkeypatch.setattr(resume_sync, 'plex_ids_watched',
                        lambda plex_type, section_ids=None: {1, 3, 4})
    resume_sync.sync_resume_points()
    assert pms.watched_requests == [True, False, True]


def test_a_difference_that_stays_is_searched_again_after_the_full_sync_interval(
        pms, dbs, monkeypatch, pkc):
    monkeypatch.setattr(resume_sync, 'plex_ids_watched',
                        lambda plex_type, section_ids=None: {1, 3})
    set_on_pms(pms, 5, viewCount=1)
    resume_sync.sync_resume_points()
    pkc.SYNC.full_sync_intervall = 60
    difference, searched = resume_sync.LAST_SEARCH['movie']
    resume_sync.LAST_SEARCH['movie'] = (difference, searched - 61)
    resume_sync.sync_resume_points()
    assert pms.watched_requests == [True, False, True, False]


def test_a_section_that_does_not_answer_is_left_out(pms, dbs, pkc, monkeypatch):
    # E.g. deleted on the PMS, or refused after a Plex Home user switch
    other = plex.plex_section(section_id=99)
    pkc.SYNC.sections.append(other)
    in_progress = PF.in_progress
    monkeypatch.setattr(PF, 'in_progress', lambda section_id, plex_type: None
                        if section_id == 99 else in_progress(section_id, plex_type))
    set_on_pms(pms, 4, viewOffset=120000)
    set_on_pms(pms, 1, viewCount=None, lastViewedAt=None)
    assert resume_sync.sync_resume_points()
    assert kodi_state(dbs)['Movie 4'] == (0, 120)
    # No search for unwatched items: the counts lack a section
    assert False not in pms.watched_requests


def test_no_change_no_refresh(pms, dbs):
    assert resume_sync.sync_resume_points()
    assert pms.refreshes == []
    assert pms.playstate_requests == []


def test_nothing_is_written_if_the_pms_does_not_answer(pms, dbs):
    set_on_pms(pms, 3, viewOffset=None)
    pms.in_progress_fails = True
    assert not resume_sync.sync_resume_points()
    assert kodi_state(dbs)['Movie 3'] == (1, 300)
    assert pms.refreshes == []


def test_sections_not_synced_are_not_asked(pms, dbs, pkc):
    pkc.SYNC.sections[0].sync_to_kodi = False
    set_on_pms(pms, 3, viewOffset=None)
    assert resume_sync.sync_resume_points()
    assert kodi_state(dbs)['Movie 3'] == (1, 300)


# The requests to the PMS

class Response(object):
    def __init__(self, status_code, plex_ids=()):
        self.status_code = status_code
        self.content = ('<MediaContainer>%s</MediaContainer>' % ''.join(
            '<Video ratingKey="%s"/>' % x for x in plex_ids)).encode()


@pytest.fixture
def requests(monkeypatch):
    """A PMS with the items 1 to 100 except 7; answers 404 for a request for
    several items if one is missing"""
    state = {'have': set(range(1, 101)) - {7}, 'urls': []}

    class DU(object):
        def downloadUrl(self, url, parameters=None, return_response=False):
            assert return_response
            state['urls'].append((url, parameters))
            if '/library/metadata/' not in url:
                return Response(200, [2, 3])
            asked = [int(x) for x in url.rsplit('/', 1)[1].split(',')]
            if not set(asked) <= state['have']:
                return Response(404)
            return Response(200, asked)

    monkeypatch.setattr(PF, 'DU', DU)
    return state


def test_in_progress_asks_for_the_section_with_the_filter(requests):
    xml = PF.in_progress(2, 'episode')
    assert [x.get('ratingKey') for x in xml] == ['2', '3']
    url, parameters = requests['urls'][0]
    assert url == '{server}/library/sections/2/all'
    assert parameters['inProgress'] == 1
    assert parameters['type'] == 4


def test_playstates_in_batches(requests):
    items = PF.playstates(range(1, 61))
    assert [int(x.get('ratingKey')) for x in items] == \
        [x for x in range(1, 61) if x != 7]


# When the resume sync runs

@pytest.mark.parametrize('method', ('GUI.OnScreensaverDeactivated',
                                    'System.OnWake'))
def test_back_at_kodi_the_resume_points_are_synced_at_once(pkc, method, monkeypatch):
    monitor = kodimonitor.KodiMonitor()
    monkeypatch.setattr(monitor, 'waitForAbort', lambda timeout=None: False)
    pkc.SYNC.run_resume_sync = False
    monitor.onNotification('xbmc', method, 'null')
    assert pkc.SYNC.run_resume_sync


def test_the_resume_sync_runs_every_interval(pkc):
    pkc.SYNC.run_resume_sync = False
    schedule = resume_sync.Schedule(1000)
    assert not schedule.due(1000 + resume_sync.INTERVAL, False)
    assert schedule.due(1001 + resume_sync.INTERVAL, False)


def test_the_resume_sync_waits_after_a_playback(pkc):
    # Not right at the stop, racing the stop's report to the PMS
    pkc.SYNC.run_resume_sync = False
    schedule = resume_sync.Schedule(1000)
    assert not schedule.due(1000 + 10 * resume_sync.INTERVAL, True)
    assert not schedule.due(1001 + 10 * resume_sync.INTERVAL, False)
    assert schedule.due(1001 + 11 * resume_sync.INTERVAL, False)

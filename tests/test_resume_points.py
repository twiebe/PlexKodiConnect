"""
Kodi's "Reset resume position" to the PMS (kodimonitor)
"""
import sqlite3

import pytest

from resources.lib import kodimonitor, plex_functions as PF
from tests import plex
from tests.test_sync_hangs import run_sync

# Plex' viewOffset is in milliseconds
OFFSET = 300000


@pytest.fixture
def pms(pkc, dbs, monkeypatch):
    """Movies 1 to 5 synced to Kodi: 1 watched, 2 started, 3 watched and
    started"""
    fake = plex.FakePMS([plex.movie(1, view_count=1),
                         plex.movie(2, view_offset=OFFSET),
                         plex.movie(3, view_count=1, view_offset=OFFSET),
                         plex.movie(4),
                         plex.movie(5)]).install(monkeypatch)
    assert run_sync(fake, plex.movie_section()).successful
    fake.scrobbles = []
    monkeypatch.setattr(PF, 'scrobble',
                        lambda plex_id, state: fake.scrobbles.append((plex_id, state)))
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


def test_an_item_pkc_did_not_sync_is_left_alone(pms, dbs):
    kodimonitor._videolibrary_onupdate({'id': 999, 'type': 'movie'})
    assert pms.scrobbles == []

"""The Plex markers of the playing item for a skin that shows its own skip
buttons (resources/lib/skin_segments.py, Nightcity's docs/segments.md)."""
import os
import types
import xml.etree.ElementTree as ET

import pytest

from resources.lib import skin_segments, skip_plex_markers
from resources.lib.plex_api import API

from . import conftest

# API.markers() of an episode: intro, a credits marker inside, the final credits
MARKERS = [(45.5, 135.5, 'intro', False),
           (1200.0, 1230.0, 'credits', False),
           (2458.0, 2520.0, 'credits', True),
           (600.0, 630.0, 'commercial', False),
           (300.0, 330.0, 'commercial', False)]


@pytest.fixture
def home(monkeypatch):
    conftest.PROPERTIES.clear()
    builtins = []
    monkeypatch.setattr(skin_segments.xbmc, 'executebuiltin', builtins.append)
    monkeypatch.setattr(skin_segments.xbmc, 'getSkinDir', lambda: 'skin.nightcity', raising=False)
    yield builtins
    conftest.PROPERTIES.clear()


def test_properties_of_a_recorded_answer():
    """/library/metadata/6?includeMarkers=1 of kdev's Plex 1.43 with an intro, credits in the
    middle and the final credits added (Plex detects them only with Plex Pass)."""
    path = os.path.join(os.path.dirname(__file__), 'data', 'episode_markers.xml')
    video = ET.parse(path).getroot()[0]
    assert skin_segments.skin_properties('6', API(video).markers()) == {
        'segments.provider': 'plugin.video.plexkodiconnect',
        'segments.item': '6',
        'segments.intro.start': '5',
        'segments.intro.end': '40',
        'segments.outro.start': '525',
        'segments.outro.end': '600',
    }


def test_properties_of_the_markers():
    assert skin_segments.skin_properties(5, MARKERS) == {
        'segments.provider': 'plugin.video.plexkodiconnect',
        'segments.item': '5',
        'segments.intro.start': '45.5',
        'segments.intro.end': '135.5',
        # the final credits, where the next episode prompt belongs
        'segments.outro.start': '2458',
        'segments.outro.end': '2520',
        'segments.commercial.start': '300',
        'segments.commercial.end': '330',
    }


def test_credits_without_final_ones_take_the_first():
    markers = [(1300.0, 1330.0, 'credits', False), (1200.0, 1230.0, 'credits', False)]
    properties = skin_segments.skin_properties(5, markers)
    assert (properties['segments.outro.start'], properties['segments.outro.end']) == ('1200', '1230')


def test_no_markers_name_the_item_only():
    assert skin_segments.skin_properties(5, []) == {
        'segments.provider': 'plugin.video.plexkodiconnect', 'segments.item': '5'}


def test_setting_replaces_the_item_before_and_tells_the_skin(home):
    conftest.PROPERTIES.update({'segments.outro.start': '500', 'segments.outro.end': '600',
                                'segments.skin': 'skin.nightcity'})
    skin_segments.set_skin_properties(6, MARKERS[:1])
    assert conftest.PROPERTIES == {
        'segments.skin': 'skin.nightcity', 'segments.provider': 'plugin.video.plexkodiconnect',
        'segments.item': '6', 'segments.intro.start': '45.5', 'segments.intro.end': '135.5'}
    assert home == ['NotifyAll(plugin.video.plexkodiconnect,segments)']


def test_clearing_leaves_the_skin_s_claim(home):
    skin_segments.set_skin_properties(5, MARKERS)
    conftest.PROPERTIES['segments.skin'] = 'skin.nightcity'
    skin_segments.clear_skin_properties()
    assert conftest.PROPERTIES == {'segments.skin': 'skin.nightcity'}


@pytest.mark.parametrize('provider, kept', [
    ('plugin.video.jellyfin', True),       # another add-on's, just set for its own item
    ('plugin.video.jellycon', True),
    ('plugin.video.plexkodiconnect', False),
    ('', False),                           # nobody's: left over, cleared
])
def test_clearing_own_leaves_another_add_on_s(home, provider, kept):
    conftest.PROPERTIES.update({'segments.provider': provider, 'segments.outro.start': '525',
                                'segments.outro.end': '600', 'segments.skin': 'skin.nightcity'})
    skin_segments.clear_own_skin_properties()
    assert ('segments.outro.start' in conftest.PROPERTIES) is kept
    assert conftest.PROPERTIES['segments.skin'] == 'skin.nightcity'


@pytest.mark.parametrize('claim, handles', [('skin.nightcity', True), ('skin.confuse', False), ('', False)])
def test_skin_handles_segments_while_it_is_the_active_skin(home, claim, handles):
    conftest.PROPERTIES['segments.skin'] = claim
    assert skin_segments.skin_handles_segments() is handles


class Player(object):
    def __init__(self):
        self.seeks = []

    def getTime(self):
        return 60.0

    def seekTime(self, seconds):
        self.seeks.append(seconds)


@pytest.mark.parametrize('auto, skin, shown, seeks', [
    ('false', True, False, []),        # the skin shows its own button
    ('false', False, True, []),        # PKC's dialog, as before
    ('true', True, False, [135.5]),    # automatic skipping stays
])
def test_skip_dialog_under_a_skin_that_shows_the_button(monkeypatch, settings, auto, skin, shown, seeks):
    shows = []
    player = Player()
    settings['enableSkipIntro'] = 'true'
    settings['enableAutoSkipIntro'] = auto
    monkeypatch.setattr(skip_plex_markers, 'skin_handles_segments', lambda: skin)
    monkeypatch.setattr(skip_plex_markers.SkipMarkerDialog, 'show', lambda self: shows.append(True))
    monkeypatch.setattr(skip_plex_markers.app, 'APP', types.SimpleNamespace(player=player, skip_markers_dialog=None))
    monkeypatch.setattr('resources.lib.windows.skip_marker.app.APP', skip_plex_markers.app.APP)
    skip_plex_markers.skip_markers(MARKERS[:1], {})
    assert bool(shows) is shown
    assert player.seeks == seeks


def test_playback_cleanup_leaves_another_add_on_s(monkeypatch, home):
    """Player.OnStop of a Jellyfin for Kodi item: its segments stay for the skin."""
    from resources.lib import kodimonitor
    monkeypatch.setattr(kodimonitor.app, 'APP', types.SimpleNamespace(skip_markers_dialog=None))
    monkeypatch.setattr(kodimonitor.app, 'CONN', types.SimpleNamespace(plex_transient_token=None))
    monkeypatch.setattr(kodimonitor.app, 'PLAYSTATE', types.SimpleNamespace(active_players=set(), item=None))
    monkeypatch.setattr(kodimonitor.utils, 'delete_temporary_subtitles', lambda: None)
    conftest.PROPERTIES.update({'segments.provider': 'plugin.video.jellyfin', 'segments.outro.start': '525'})
    kodimonitor._playback_cleanup()
    assert conftest.PROPERTIES['segments.outro.start'] == '525'
    conftest.PROPERTIES['segments.provider'] = 'plugin.video.plexkodiconnect'
    kodimonitor._playback_cleanup()
    assert 'segments.outro.start' not in conftest.PROPERTIES


@pytest.mark.parametrize('enable, auto, published', [
    ('true', 'false', True),     # a button
    ('false', 'false', False),   # switched off: no button
    ('true', 'true', False),     # automatic skip: PKC skips, a button would flash up
])
def test_only_marker_types_with_a_button_go_to_the_skin(settings, enable, auto, published):
    settings['enableSkipIntro'] = enable
    settings['enableAutoSkipIntro'] = auto
    settings['enableSkipCredits'] = 'true'
    settings['enableAutoSkipCredits'] = 'false'
    kinds = [m[2] for m in skip_plex_markers.button_markers(MARKERS)]
    assert ('intro' in kinds) is published
    assert 'credits' in kinds

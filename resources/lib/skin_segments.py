#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
The Plex markers of the playing item for a skin that shows its own skip
buttons, as Home window properties (Nightcity's docs/segments.md):
segments.<kind>.start and .end in seconds, the first segment of each kind,
segments.item, the Plex id they belong to, and segments.provider, this add-on.
Once they are set PKC sends NotifyAll(plugin.video.plexkodiconnect, segments),
on which a skin takes them, so it never reads the markers of the item before
as those of the item now playing. They are cleared when the item ends or the
next one starts. While the skin named in segments.skin is active, PKC shows no
skip dialog of its own.
"""
from logging import getLogger

import xbmc
import xbmcgui

LOG = getLogger('PLEX.skin_segments')

PROPERTY = 'segments'
PROVIDER = 'plugin.video.plexkodiconnect'
SKIN_HANDLES = 'segments.skin'
# Plex marker types; credits are the outro of the interface
KINDS = {'intro': 'intro', 'credits': 'outro', 'commercial': 'commercial'}
ALL_KINDS = ('intro', 'recap', 'outro', 'preview', 'commercial')


def _home():
    return xbmcgui.Window(10000)


def _seconds(value):
    return '{:.3f}'.format(value).rstrip('0').rstrip('.')


def skin_properties(plex_id, markers):
    """
    The Home window properties for MARKERS (as API.markers() returns them:
    start, end, type, final) of PLEX_ID: the first marker of each kind. For
    the credits the final ones, at the end of the video, where Plex has them:
    a skin brings up its next episode prompt there.
    """
    properties = {PROPERTY + '.provider': PROVIDER,
                  PROPERTY + '.item': '' if plex_id is None else str(plex_id)}
    first = {}
    for start, end, typus, final in markers or []:
        kind = KINDS.get(typus)
        if kind is None or start is None or end is None or end <= start:
            continue
        rank = (not final, start) if kind == 'outro' else (False, start)
        if kind not in first or rank < first[kind][0]:
            first[kind] = (rank, start, end)
    for kind, (_, start, end) in first.items():
        properties['%s.%s.start' % (PROPERTY, kind)] = _seconds(start)
        properties['%s.%s.end' % (PROPERTY, kind)] = _seconds(end)
    return properties


def set_skin_properties(plex_id, markers):
    clear_skin_properties()
    home = _home()
    properties = skin_properties(plex_id, markers)
    for key, value in properties.items():
        home.setProperty(key, value)
    LOG.info('Segments for the skin: item %s, %s', plex_id,
             sorted(key[len(PROPERTY) + 1:] for key in properties
                    if key.count('.') == 2))
    xbmc.executebuiltin('NotifyAll(%s,segments)' % PROVIDER)


def clear_own_skin_properties():
    """
    Clear the properties unless another add-on set them: Jellyfin for Kodi
    or JellyCon may just have set theirs for their own item.
    """
    if _home().getProperty(PROPERTY + '.provider') in ('', PROVIDER):
        clear_skin_properties()


def clear_skin_properties():
    home = _home()
    home.clearProperty(PROPERTY + '.provider')
    home.clearProperty(PROPERTY + '.item')
    for kind in ALL_KINDS:
        home.clearProperty('%s.%s.start' % (PROPERTY, kind))
        home.clearProperty('%s.%s.end' % (PROPERTY, kind))


def skin_handles_segments():
    skin = _home().getProperty(SKIN_HANDLES)
    return bool(skin) and skin == xbmc.getSkinDir()

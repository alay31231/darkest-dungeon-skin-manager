"""Shared role classification for display, presets and generated resources."""

from pathlib import PurePosixPath

OFFICIAL_HERO_IDS = (
    'abomination', 'antiquarian', 'arbalest', 'bounty_hunter', 'crusader',
    'duelist', 'flagellant', 'grave_robber', 'hellion', 'highwayman',
    'houndmaster', 'jester', 'leper', 'man_at_arms', 'musketeer',
    'occultist', 'plague_doctor', 'runaway', 'shieldbreaker', 'vestal',
)
_OFFICIAL = frozenset(OFFICIAL_HERO_IDS)


def is_official_hero(hero):
    return str(hero).strip().casefold() in _OFFICIAL


def is_mod_hero_path(relative):
    parts = PurePosixPath(str(relative).replace('\\', '/')).parts
    return any(part.casefold() == 'heroes' and not is_official_hero(parts[index + 1])
               for index, part in enumerate(parts[:-1]))
